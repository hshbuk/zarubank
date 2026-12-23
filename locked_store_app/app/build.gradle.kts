plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

val lockedRepoUrl = (project.findProperty("LOCKED_REPO_URL") as String?)
    ?: System.getenv("LOCKED_REPO_URL")
    ?: "https://hshbuk.github.io/zarubank/fdroid/repo"

val storeDisplayName = (project.findProperty("STORE_NAME") as String?)
    ?: System.getenv("STORE_NAME")
    ?: "חנות מסוננת"

android {
    namespace = "il.filtered.store"
    compileSdk = 34

    defaultConfig {
        applicationId = "il.filtered.store"
        minSdk = 24
        targetSdk = 34
        versionCode = 1
        versionName = "1.0.0"

        buildConfigField("String", "LOCKED_REPO_URL", "\"${lockedRepoUrl.trimEnd('/')}\"")
        resValue("string", "app_name", storeDisplayName)
    }

    signingConfigs {
        val ksPath = System.getenv("SIGNING_KEYSTORE_PATH")
        if (!ksPath.isNullOrBlank() && file(ksPath).exists()) {
            create("release") {
                storeFile = file(ksPath)
                storePassword = System.getenv("FDROID_KEYSTORE_PASS") ?: ""
                keyAlias = System.getenv("FDROID_KEY_ALIAS") ?: "repokey"
                keyPassword = System.getenv("FDROID_KEY_PASS") ?: System.getenv("FDROID_KEYSTORE_PASS") ?: ""
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            val relSigning = signingConfigs.findByName("release")
            if (relSigning != null) {
                signingConfig = relSigning
            }
        }
    }

    buildFeatures {
        buildConfig = true
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions {
        jvmTarget = "17"
    }
}

dependencies {
    implementation("androidx.core:core-ktx:1.13.1")
    implementation("androidx.appcompat:appcompat:1.7.0")
    implementation("com.google.android.material:material:1.12.0")
    implementation("androidx.recyclerview:recyclerview:1.3.2")
    implementation("androidx.swiperefreshlayout:swiperefreshlayout:1.1.0")
}
