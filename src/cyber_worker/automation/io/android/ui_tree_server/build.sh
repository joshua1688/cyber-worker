#!/bin/sh
# 编译手机端的读控件服务 → ui-tree-server.jar（成品随代码一起放着，改了 UiTreeServer.java 才要重新编译）。
# 要 JDK 17+、d8（Android 命令行工具里）和 android.jar：ANDROID_JAR=/路径/android.jar ./build.sh
set -e
cd "$(dirname "$0")"
: "${ANDROID_JAR:?写上 android.jar 的路径（API 34）}"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
javac --release 11 -cp "$ANDROID_JAR" -d "$tmp" UiTreeServer.java
d8 --release --min-api 26 --lib "$ANDROID_JAR" --output ui-tree-server.jar "$tmp"/cw/uitree/*.class
