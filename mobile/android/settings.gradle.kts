pluginManagement {
    val flutterSdkPath =
        run {
            val properties = java.util.Properties()
            file("local.properties").inputStream().use { properties.load(it) }
            val flutterSdkPath = properties.getProperty("flutter.sdk")
            require(flutterSdkPath != null) { "flutter.sdk not set in local.properties" }
            flutterSdkPath
        }

    includeBuild("$flutterSdkPath/packages/flutter_tools/gradle")

    repositories {
        // 阿里云镜像前置（maven.google.com/中央仓本机不可直连，2026-09-29 实测）
        maven { url = uri("https://maven.aliyun.com/repository/gradle-plugin") }
        maven { url = uri("https://maven.aliyun.com/repository/google") }
        maven { url = uri("https://maven.aliyun.com/repository/public") }
        google()
    }
}

plugins {
    id("dev.flutter.flutter-plugin-loader") version "1.0.0"
    // Flutter 3.50.1 的构建依赖校验下限：AGP ≥ 9.1.1、Kotlin ≥ 2.4.10（低于即构建失败）；
    // Gradle ≥ 9.3.1 即可（wrapper 仍是 9.3.1）。官方 3.50.1 新工程模板用 AGP 9.3.1 +
    // Kotlin 2.4.20 + Gradle 9.5.0，未对齐前每次构建会多三条「即将不再支持」告警，不影响出包。
    id("com.android.application") version "9.1.1" apply false
    id("org.jetbrains.kotlin.android") version "2.4.10" apply false
}

include(":app")
