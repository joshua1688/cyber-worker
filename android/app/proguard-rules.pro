# 网页里叫得到的方法按名字找
-keepclassmembers class com.cyberworker.phone.** { @android.webkit.JavascriptInterface <methods>; }
# 识别二维码的原生库按名字找 Java 类
-keep class zxingcpp.** { *; }
