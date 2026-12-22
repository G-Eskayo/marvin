// A minimal Android app the marvin-build image builds once (provision.sh), so a frozen image is known to build
// Android: JDK, SDK platform and build-tools, Google's Maven and Maven Central all reachable (marvin#1786).
pluginManagement {
    repositories { google(); mavenCentral(); gradlePluginPortal() }
}
dependencyResolutionManagement {
    repositories { google(); mavenCentral() }
}
rootProject.name = "android-hello"
include(":app")
