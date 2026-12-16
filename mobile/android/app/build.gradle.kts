import java.io.FileInputStream
import java.util.Properties

plugins {
    id("com.android.application")
    // The Flutter Gradle Plugin must be applied after the Android and Kotlin Gradle plugins.
    id("dev.flutter.flutter-gradle-plugin")
}

val keystorePropertiesFile = rootProject.file("key.properties")
val keystoreProperties = Properties()
val hasReleaseKeystore = keystorePropertiesFile.exists()
if (hasReleaseKeystore) {
    keystoreProperties.load(FileInputStream(keystorePropertiesFile))
}

val syncLegalNotices by tasks.registering(Sync::class) {
    from(rootProject.file("../../LICENSE"))
    from(rootProject.file("../../THIRD-PARTY-NOTICES.md"))
    from(rootProject.file("../../licenses")) { into("licenses") }
    into(layout.buildDirectory.dir("generated/legalAssets/legal"))
}

tasks.named("preBuild") {
    dependsOn(syncLegalNotices)
}

android {
    sourceSets.getByName("main").assets.srcDir(layout.buildDirectory.dir("generated/legalAssets").get().asFile)
    namespace = "com.jianji.jianji_mobile"
    // Round29 A1：receive_sharing_intent 要求 compileSdk 37（compileSdk 向后兼容；target/min 不动）。
    // AGP 9.1 推荐上限是 36，越限时加系统属性 suppressUnsupportedCompileSdk 压制告警。
    compileSdk = 37
    ndkVersion = flutter.ndkVersion

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    signingConfigs {
        if (hasReleaseKeystore) {
            create("release") {
                keyAlias = keystoreProperties["keyAlias"] as String
                keyPassword = keystoreProperties["keyPassword"] as String
                storeFile = file(keystoreProperties["storeFile"] as String)
                storePassword = keystoreProperties["storePassword"] as String
            }
        }
    }

    defaultConfig {
        // TODO: Specify your own unique Application ID (https://developer.android.com/studio/build/application-id.html).
        applicationId = "com.jianji.jianji_mobile"
        // You can update the following values to match your application needs.
        // For more information, see: https://flutter.dev/to/review-gradle-config.
        minSdk = flutter.minSdkVersion
        targetSdk = flutter.targetSdkVersion
        // Uses the version code from pubspec.yaml. When using split APKs, 1000 * ABI_VERSION
        // is added automatically by Flutter. (https://developer.android.com/studio/build/configure-apk-splits#configure-APK-versions)
        // You can force using the value of versionCode by specifying the `-P force-version-code-ignoring-abi=true`
        // flag during build.
        versionCode = flutter.versionCode
        versionName = flutter.versionName
    }

    buildTypes {
        release {
            // 有 jianji-release.keystore 时用正式签名。缺失时 fail fast（2026-10-11 OWASP
            // 审计 #4：原先仅 logger.error 后回落 debug 签名，「红字告警不中断」挡不住
            // 自动化流水线产出假正式包——debug 证书与正式包无法互相覆盖安装，2026-09-30
            // 审计 M3 同源问题）。任何正式构建路径（CI release.yml / build-android.ps1 /
            // 本机预览包）都必须先备好 mobile/android/key.properties；调试跑 assembleDebug
            // / flutter run 不受影响（只拦 release buildType）。
            signingConfig = if (hasReleaseKeystore) {
                signingConfigs.getByName("release")
            } else {
                throw GradleException(
                    "简记 release 构建缺少 mobile/android/key.properties（正式签名配置）。\n" +
                    "已拒绝构建：debug 签名不允许用于 release 产物（假正式包防护）。\n" +
                    "本机调试请用 flutter run / assembleDebug；正式构建请先放置 key.properties。"
                )
            }
        }
    }
}

kotlin {
    compilerOptions {
        jvmTarget = org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17
    }
}

flutter {
    source = "../.."
}
