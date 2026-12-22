#!/bin/bash
# Runs INSIDE a throwaway marvin-test VM (build-builder-image.sh, marvin #950) and turns it into the marvin-build image:
# what a ticket build needs, and no credentials. Every version is pinned here; change one and rebuild the image.
# Claude Code is pinned to the Macs' version, so a box build behaves like a Mac build.
set -euo pipefail
CLAUDE_VERSION=2.1.314
NODE_VERSION=v24.21.0   # the box's own Node
NPM_VERSION=12.0.2      # the box's npm (npm 12 runs only allow-listed install scripts, dashboard/package.json)
REPO_URL=https://github.com/G-Eskayo/marvin.git   # public: cloned without a credential
# Android (marvin#1786). Java 21: Debian 13 has no 17, the Macs build with 21 (owner, 2026-12-17), and the Android
# Gradle plugin needs 17 or newer. Platform 36 = Seal Speak's target (clarity-captions docs/design/android-plan.md).
# cmdline-tools from dl.google.com with the SHA-1 Google's repository index publishes for it.
JDK_PACKAGE=openjdk-21-jdk-headless
ANDROID_HOME=/opt/android-sdk
CMDLINE_TOOLS_ZIP=commandlinetools-linux-17093898_latest.zip
CMDLINE_TOOLS_SHA1=004febf4fc1c08a429c3a8bb9811ce5b48c69652
ANDROID_PACKAGES=("platform-tools" "platforms;android-36" "build-tools;36.1.0")
ANDROID_SYSTEM_IMAGE="system-images;android-36;google_apis;x86_64"
ANDROID_MIN_FREE_GB=4
GRADLE_VERSION=9.9.4   # the smoke build's Gradle; projects bring their own wrapper
GRADLE_SHA256=b2e9488498a2495d12f499d55c9a16fc48b1961ef051d384e13276e333de9f9b
here="$(cd "$(dirname "$0")" && pwd)"
step() { printf '\n== %s\n' "$*"; }
export DEBIAN_FRONTEND=noninteractive PATH="$HOME/.local/bin:/usr/local/bin:$PATH"

step "apt: git, rg, gh, build tools (Debian's older Node goes)"
sudo apt-get update -q
sudo apt-get purge -y -q nodejs npm >/dev/null 2>&1 || true
sudo apt-get install -y -q --no-install-recommends git curl ca-certificates rsync jq build-essential xz-utils ripgrep gh
sudo apt-get autoremove -y -q

step "Node $NODE_VERSION (nodejs.org build, checksum-verified), npm $NPM_VERSION, corepack + pnpm"
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
tarball="node-$NODE_VERSION-linux-x64.tar.xz"
curl -fsSL -o "$tmp/SHASUMS256.txt" "https://nodejs.org/dist/$NODE_VERSION/SHASUMS256.txt"
curl -fsSL -o "$tmp/$tarball" "https://nodejs.org/dist/$NODE_VERSION/$tarball"
(cd "$tmp" && grep " $tarball\$" SHASUMS256.txt | sha256sum -c -)
sudo tar -xJf "$tmp/$tarball" -C /usr/local --strip-components=1 --no-same-owner
sudo /usr/local/bin/npm install -g --no-fund --no-audit -q "npm@$NPM_VERSION"
sudo /usr/local/bin/corepack enable
COREPACK_ENABLE_DOWNLOAD_PROMPT=0 pnpm --version   # fetches pnpm once, into the image's corepack cache

step "Claude Code $CLAUDE_VERSION"
curl -fsSL https://claude.ai/install.sh | bash -s "$CLAUDE_VERSION"
claude --version | grep -q "^$CLAUDE_VERSION " || { echo "claude is not $CLAUDE_VERSION" >&2; exit 1; }

step "MARVIN engine + venv (Python 3.11, CPU torch)"
rm -rf "$HOME/.agents"
git clone -q "$REPO_URL" "$HOME/.agents"
uv venv -q --python 3.11 "$HOME/.agents/venv"
uv pip install -q --python "$HOME/.agents/venv/bin/python" --index-strategy unsafe-best-match \
  --extra-index-url https://download.pytorch.org/whl/cpu -r "$here/requirements.txt"
"$HOME/.agents/venv/bin/python" -c "import pytest, xdist, pytest_timeout, torch; print('venv ok, torch', torch.__version__)"

step "Android: Java $JDK_PACKAGE, the SDK from Google's repository, and a smoke build (marvin#1786)"
# Room inside the VM's disk first: the SDK, Gradle and the smoke build's downloads need about 3 GB. Refuse, never fill it.
avail_gb="$(df --output=avail -BG / | tail -1 | tr -dc 0-9)"
if [ "${avail_gb:-0}" -lt "$ANDROID_MIN_FREE_GB" ]; then
  echo "only ${avail_gb} GB free in the VM; the Android tools need $ANDROID_MIN_FREE_GB GB" >&2; exit 1
fi
sudo apt-get install -y -q --no-install-recommends "$JDK_PACKAGE" unzip
java_home="$(dirname "$(dirname "$(readlink -f "$(command -v java)")")")"
sudo install -d -o "$(id -u)" -g "$(id -g)" "$ANDROID_HOME"
curl -fsSL -o "$tmp/cmdline-tools.zip" "https://dl.google.com/android/repository/$CMDLINE_TOOLS_ZIP"
echo "$CMDLINE_TOOLS_SHA1  $tmp/cmdline-tools.zip" | sha1sum -c -
unzip -q "$tmp/cmdline-tools.zip" -d "$tmp/ct"
mkdir -p "$ANDROID_HOME/cmdline-tools"
mv "$tmp/ct/cmdline-tools" "$ANDROID_HOME/cmdline-tools/latest"
sdkmanager="$ANDROID_HOME/cmdline-tools/latest/bin/sdkmanager"
export JAVA_HOME="$java_home" ANDROID_HOME
# Answer any licence prompt with yes. Current cmdline-tools no longer ask and exit at once, so `yes` dies of SIGPIPE:
# pipefail is off inside, and only the tool's own exit code counts.
answer_yes() {
  ( set +o pipefail; yes | "$@" >/dev/null )
}
answer_yes "$sdkmanager" --licenses
answer_yes "$sdkmanager" --install "${ANDROID_PACKAGES[@]}"
test -d "$ANDROID_HOME/platforms/android-36" || { echo "sdkmanager did not install platforms;android-36" >&2; exit 1; }
# The emulator only with KVM inside the VM (nested virtualisation) and only when asked: a system image is ~1.5 GB and
# no verify step uses it yet (config/mac-mini-2012/README.md says what the box has).
if [ "${ANDROID_EMULATOR:-0}" = 1 ]; then
  if [ -e /dev/kvm ]; then
    answer_yes "$sdkmanager" --install emulator "$ANDROID_SYSTEM_IMAGE"
  else
    echo "ANDROID_EMULATOR=1 but this VM has no /dev/kvm: no emulator installed" >&2; exit 1
  fi
fi
printf 'export ANDROID_HOME=%s JAVA_HOME=%s\n' "$ANDROID_HOME" "$java_home" | sudo tee /etc/profile.d/android.sh >/dev/null

# Smoke build: a minimal app (builder/android-hello) built and unit-tested with a checksum-verified Gradle. Nothing
# from it stays in the image: the project, Gradle and its download cache are removed after.
curl -fsSL -o "$tmp/gradle.zip" "https://services.gradle.org/distributions/gradle-$GRADLE_VERSION-bin.zip"
echo "$GRADLE_SHA256  $tmp/gradle.zip" | sha256sum -c -
unzip -q "$tmp/gradle.zip" -d "$tmp"
cp -R "$here/android-hello" "$tmp/android-hello"
"$tmp/gradle-$GRADLE_VERSION/bin/gradle" -p "$tmp/android-hello" --no-daemon -q assembleDebug testDebugUnitTest
test -f "$tmp/android-hello/app/build/outputs/apk/debug/app-debug.apk" || { echo "the smoke build made no APK" >&2; exit 1; }
echo "Android smoke build: APK built, unit test passed"
rm -rf "$tmp/android-hello" "$tmp/gradle-$GRADLE_VERSION" "$tmp/gradle.zip" "$HOME/.gradle" "$HOME/.android"

step "Tidy: caches that only make the image bigger"
rm -rf "$HOME/.cache/uv" "$HOME/.npm/_cacache"
sudo apt-get clean

step "No credentials in the image (ADR 0069: the push credential and the login are handed in per run)"
bad=0
for f in "$HOME/.claude/.credentials.json" "$HOME/.claude/.oauth-token" "$HOME/.claude/.gh-token" \
         "$HOME/.claude/.marvin-bot-token" "$HOME/.claude/.anthropic-api-key" "$HOME/.config/gh/hosts.yml" \
         "$HOME/.git-credentials" "$HOME/.netrc"; do
  if [ -e "$f" ]; then echo "credential file in the image: $f" >&2; bad=1; fi
done
if [ -f "$HOME/.claude.json" ] && grep -Eq '"(primaryApiKey|oauthAccount)"' "$HOME/.claude.json"; then
  echo "a login in ~/.claude.json" >&2; bad=1
fi
if git -C "$HOME/.agents" config --get-regexp '^(credential|http\..*extraheader)' >/dev/null; then
  echo "a git credential setting in the clone" >&2; bad=1
fi
[ "$bad" = 0 ] || exit 1

step "Versions"
printf 'python %s\nnode %s\nnpm %s\npnpm %s\ngit %s\nrg %s\ngh %s\nclaude %s\njava %s\nandroid %s\n' \
  "$("$HOME/.agents/venv/bin/python" -V 2>&1 | cut -d' ' -f2)" "$(node -v)" "$(npm -v)" "$(pnpm -v)" \
  "$(git --version | cut -d' ' -f3)" "$(rg --version | head -1 | cut -d' ' -f2)" "$(gh --version | head -1 | cut -d' ' -f3)" \
  "$(claude --version | cut -d' ' -f1)" "$(java -version 2>&1 | head -1 | cut -d'"' -f2)" \
  "$(ls "$ANDROID_HOME/platforms" "$ANDROID_HOME/build-tools" | grep -v ':$' | grep . | tr '\n' ' ')" \
  | tee "$HOME/.marvin-build-versions"
df -h / | tail -1
