# 照片无损导出

把 iPhone 相册的原始文件通过数据线拉到 Windows。实况照片通常由一张 HEIC 和一个配套 MOV 组成，电脑端会尽量成对处理。文件内容不会重新编码。

## 日常操作

1. iPhone 相册选片 → 分享 → **存储到文件** →「我的 iPhone」→「照片无损导出」→「导入」。保持手机解锁，连接数据线。已打开 App 的话，照片也可能被移入它的内部暂存区，电脑同样能拉取。
2. 在电脑上双击 **拉取.bat**。原片默认保存在仓库根目录下的 `PhotoExport/`，Git 会忽略整个目录。Windows 需要安装「Apple 设备」或 iTunes 的驱动，第一次连接还需在手机上确认信任电脑。
3. 等拉取结束，双击 **整理.bat**。脚本先检查本批原片的像素，显示重复数量和各月文件数。输入 `Y` 确认移动，直接回车取消。完成后原片位于仓库内的 `PhotoArchive/年.月/`，例如 `2025.6/` 和 `2026.6/`。暂存目录不留副本，Git 也忽略整个归档目录。
4. 确认归档文件存在且可打开，再在 App 里清空手机暂存区。下次拉取前若手机里仍留有同一批文件，会重新下载。

首次使用前安装依赖。

~~~powershell
python -m pip install -r pc/requirements.txt
python -m pip install -r pc/requirements-archive.txt
~~~

## 像素去重与按月移动

- 只在本批 `PhotoExport/` 内查重。按照片方向校正后比较原尺寸像素和色彩配置，无法安全比较的原片保留。重复项移入回收站。
- 同目录同主文件名的照片、MOV 和编辑文件一起移动。静态画面相同但视频不同的 Live Photo 分别保留。若仅有一张静态副本，优先保留完整实况。文件名冲突时整套使用相同序号。
- 月份优先取 App 暂存目录中的拍摄日期，其次取照片 EXIF，最后取文件修改时间。配套视频跟随照片月份。
- 同卷优先使用硬链接，整组就绪后移除源路径。跨卷或不支持硬链接时先复制并校验 SHA-256，再移除源文件。

也可在命令行运行。第一条只预览，第二条预览后确认，第三条直接执行。可用 `--source` 和 `--dest` 指定其他源目录和归档目录。

~~~powershell
python pc/archive.py
python pc/archive.py --confirm
python pc/archive.py --apply
~~~

## USB 拉取

~~~powershell
python pc/pull.py --list
python pc/pull.py
python pc/pull.py --app 完整的重签名AppID
~~~

命令行和双击脚本使用同一个默认目录。若用 `--dest` 自定义拉取目录，续传时请沿用该目录，归档时用 `--source` 指向它。

| 手机容器目录 | 电脑暂存位置 |
| --- | --- |
| Documents/导入 | 暂存根目录 |
| Documents/Inbox | Inbox/ |
| Library/Application Support/PhotoExport/photos | photos/ |
| 旧容器中的 Documents/photos | photos/ |

USB 直接列出容器目录。每个文件先写到同目录的临时文件，长度核对通过后才使用正式名称。拔线或锁屏后可重跑。同名、同大小且修改时间一致的文件会跳过。USB 文件长度检查用于发现截断，断点跳过依赖设备元数据。

使用 Sideloadly 重签后，App ID 可能有团队后缀。脚本自动识别唯一的匹配项，可用 --app 处理安装了多个版本的情况。遇到反复在 0% 中断，先解锁手机并保持亮屏。容器访问仍失败时，可以用 iMazing 或爱思助手手动导出。

## 手动导出和历史备份

当前版本可从「文件」App 或容器工具导出原片，再用归档命令处理。历史备份如包含 manifest.csv 或 index.txt，可继续用下列命令复验。manifest 包含历史哈希，index 只有大小和路径。压缩包使用 ZIP_STORED。

~~~powershell
python pc/verify.py 'D:\历史备份'
python pc/verify.py 'D:\历史备份' --zip
~~~

## 代码分工和开发

- ios/App/App/SharedIn.swift 负责导入和按拍摄日期暂存，AppStorage.swift 负责目录和历史数据迁移，AppState.swift 负责界面状态和文件操作调度。
- ios/App/ShareExtension 是备选分享入口。免费签名可能没有 App Group，常用流程走「存储到文件」。
- pc/pull.py 负责 USB 下载和重跑，pc/archive.py 负责电脑端像素去重和归档，pc/verify.py 读取历史清单。
- PC 回归使用 Windows 即可运行。iOS 用 XcodeGen 生成工程，GitHub Actions 构建未签名 IPA 并运行核心和模拟器测试。

~~~powershell
python -m pip install -r pc/requirements-archive.txt
python -m unittest discover -s pc -p 'test_*.py'
~~~

~~~sh
cd ios/App
xcodegen generate
~~~
