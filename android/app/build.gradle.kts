import java.util.Properties

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

// 签名信息在仓库外面（CW_KEYSTORE 指向的 properties：storeFile、password、alias）；没有就只能打调试包
val signing = System.getenv("CW_KEYSTORE")?.let { path -> Properties().apply { file(path).inputStream().use(::load) } }

android {
    namespace = "com.cyberworker.phone"
    compileSdk = 35
    defaultConfig {
        applicationId = "com.cyberworker.phone"
        minSdk = 26
        targetSdk = 35
        versionCode = 1
        versionName = "1.0.0"
        ndk { abiFilters += listOf("arm64-v8a", "armeabi-v7a") }
    }
    if (signing != null) signingConfigs.create("release") {
        storeFile = file(signing.getProperty("storeFile"))
        storePassword = signing.getProperty("password")
        keyAlias = signing.getProperty("alias")
        keyPassword = signing.getProperty("password")
    }
    buildTypes {
        release {
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
            signingConfig = signingConfigs.findByName("release")
        }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions { jvmTarget = "17" }
}

dependencies {
    implementation("androidx.activity:activity-ktx:1.10.1")
    implementation("androidx.core:core-ktx:1.15.0")
    implementation("androidx.camera:camera-camera2:1.4.2")
    implementation("androidx.camera:camera-lifecycle:1.4.2")
    implementation("androidx.camera:camera-view:1.4.2")
    implementation("io.github.zxing-cpp:android:2.2.0")
    testImplementation("junit:junit:4.13.2")
}
