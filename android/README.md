# 安卓 App

很薄的原生壳：扫电脑上的二维码配对，之后用网页视图打开电脑上的助手页（`/m`），界面都在电脑那边。

- `Invite` 认二维码，`PinnedHttp` 配对和认证书（只认扫码拿到的指纹），`Finder` 在电脑换地址后按 mDNS 找回来，
  `ScanActivity` 扫码，`MainActivity` 欢迎页 / 连不上 / 助手页。
- 打包：JDK 17、Android SDK 35、Gradle 8.11，`gradle testDebugUnitTest assembleDebug`。
  正式包要签名：环境变量 `CW_KEYSTORE` 指向一个 properties（`storeFile`、`password`、`alias`），签名文件不进仓库。
