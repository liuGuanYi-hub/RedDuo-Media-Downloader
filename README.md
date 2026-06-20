# RedDuo Media Downloader

一个源码可运行的 Python 3.12 桌面小工具。粘贴公开的小红书或抖音链接后，程序会先解析公开可访问的图片和视频候选；你勾选想要的媒体后，再保存到本项目的 `downloads` 目录。

## 使用方式

```powershell
python run.py
```

基本流程：

1. 粘贴小红书或抖音公开链接。
2. 选择要解析的媒体类型：图片、视频，或两者都选。
3. 点击 `解析媒体`。
4. 在媒体候选区勾选要下载的图片或视频。
5. 点击 `下载选中`。

下载目录：

```text
D:\zzd_project\cursor\media\downloads
```

每次下载会创建类似下面的目录：

```text
downloads\douyin\20260620_153012_1234567890\
downloads\xiaohongshu\20260620_153012_abcdef123456\
```

目录内会保存媒体文件和 `metadata.json`。

## yt-dlp 支持

程序会优先使用项目内的：

```text
tools\yt-dlp.exe
```

如果该文件不存在，程序会自动退回公开页面解析。退回模式对图片通常更直接，对视频的成功率会受平台页面变化影响。

当前实现不会自动下载 `yt-dlp.exe`。如果之后需要增加自动下载能力，应先确认下载大小和保存位置，并经用户允许后再执行。

## 范围和限制

- 只处理公开可访问链接。
- 不绕过登录、权限、DRM 或平台风控。
- 默认保存最高“公开可获取”的媒体，不承诺原片质量或去水印。
- 平台页面结构会变化，失败时请查看窗口日志里的具体原因。

## 运行测试

```powershell
$env:PYTHONDONTWRITEBYTECODE='1'
python -m unittest discover -s tests
```
