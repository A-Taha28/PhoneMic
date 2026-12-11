# Add project specific ProGuard rules here.
# You can control the set of applied configuration files using the
# proguardFiles setting in build.gradle.
#
# For more details, see
#   http://developer.android.com/guide/developing/tools/proguard.html

# If your project uses WebView with JS, uncomment the following
# and specify the fully qualified class name to the JavaScript interface
# class:
#-keepclassmembers class fqcn.of.javascript.interface.for.webview {
#   public *;
#}

# Keep manifest-declared Activity and Service entry points intact across R8 shrinking.
-keep class com.example.MainActivity { *; }
-keep class com.example.PhoneMicService { *; }
-keep class com.example.PhoneMicTileService { *; }
-keep class com.example.FloatingMicOverlayService { *; }

# CameraX discovers Camera2Config.DefaultProvider via reflection from manifest metadata.
-keep class androidx.camera.camera2.Camera2Config$DefaultProvider { *; }

# Preserve ZXing enum values()/valueOf() used by EnumMap<DecodeHintType, ...> and BarcodeFormat hints.
-keepclassmembers enum com.google.zxing.** {
    public static **[] values();
    public static ** valueOf(java.lang.String);
}

# Preserve source/line numbers in stack traces while obfuscating original file names.
-keepattributes SourceFile,LineNumberTable
-renamesourcefileattribute SourceFile
