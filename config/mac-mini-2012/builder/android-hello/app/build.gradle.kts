plugins { id("com.android.application") }

android {
    namespace = "box.hello"
    compileSdk = 36
    buildToolsVersion = "36.1.0"
    defaultConfig { applicationId = "box.hello"; minSdk = 29; targetSdk = 36 }
    compileOptions { sourceCompatibility = JavaVersion.VERSION_17; targetCompatibility = JavaVersion.VERSION_17 }
}

dependencies { testImplementation("junit:junit:4.13.2") }
