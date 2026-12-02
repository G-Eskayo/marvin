#!/bin/bash
# Provision nod-trial VM: install Docker, Nod, and prepare for email/calendar automation testing.
# Part of the golden-image build (config/mac-mini-2012/build-nod-trial.sh).
# Runs inside a disposable marvin-test VM with NAT network access.
set -euo pipefail

echo "[nod-trial-provision] starting provisioning"

# Check for credentials in environment (refuse to freeze an image with any secret)
if [ -n "${ANTHROPIC_API_KEY:-}" ] || [ -n "${GOOGLE_API_KEY:-}" ] || [ -n "${GITHUB_TOKEN:-}" ]; then
    echo "[nod-trial-provision] REFUSED: secrets detected in environment" >&2
    exit 1
fi

# Update system packages
echo "[nod-trial-provision] updating system packages"
sudo apt-get update -qq
sudo apt-get install -y -qq curl gnupg lsb-release ca-certificates apt-transport-https

# Install Docker (from official Docker repository)
echo "[nod-trial-provision] installing Docker"
sudo install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/debian/gpg | sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg
sudo chmod a+r /etc/apt/keyrings/docker.gpg
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/debian $(lsb_release -cs) stable" | \
  sudo tee /etc/apt/sources.list.d/docker.list > /dev/null
sudo apt-get update -qq
sudo apt-get install -y -qq docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin

# Add marvin user to docker group (for running Docker without sudo)
sudo usermod -aG docker marvin

# Install Docker Compose (standalone version if needed)
echo "[nod-trial-provision] Docker and dependencies installed"

# Verify Docker installation
sudo docker --version
sudo systemctl status docker

# Clean up apt cache to reduce image size
sudo apt-get clean -qq
sudo rm -rf /var/lib/apt/lists/*

echo "[nod-trial-provision] provisioning complete"
