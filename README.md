# 照片无损导出

把 iPhone 相册的原始文件通过数据线拉到 Windows。实况照片通常由一张 HEIC 和一个配套 MOV 组成，电脑端会尽量成对处理。文件内容不会重新编码。

## 日常操作

1. iPhone 相册选片 → 分享 → **存储到文件** →「我的 iPhone」→「照片无损导出」→「导入」。保持手机解锁，连接数据线。已打开 App 的话，照片也可能被移入它的内部暂存区，电脑同样能拉取。
2. 在电脑上双击 **拉取.bat**。默认拉到 E:\projects\PhotoExport。Windows 需要安装「Apple 设备」或 iTunes 的驱动，第一次连接还需在手机上确认信任电脑。
3. 核对本批源目录的文件数。下列第一条命令预览去重和归档数量，第二条执行。

~~~powershell
python pc/archive.py
python pc/archive.py --apply
~~~

默认归档到 F:\Photo 的同级 YYYY_MM 文件夹。两个路径均可通过 --source 和 --dest 指定。需要先安装对应依赖。

~~~powershell
python -m pip install -r pc/requirements.txt
python -m pip install -r pc/requirements-archive.txt
~~~

归档只查这批源文件内部的原尺寸静态像素。静态像素一致且配套视频或编辑文件也一致时，重复项先移入回收站。带不同配套视频的 Live Photo 会成套保留。写入目标后，校验文件字节再移除源文件。目标同名但内容不同会加序号；此时一套 Live Photo 使用同一个序号。日期优先取 App 暂存目录的拍摄日期，平铺照片优先取 EXIF，其它文件使用保留下来的文件时间。

拉取、归档完成后，在电脑上确认文件存在且可打开，再在 App 里清空手机暂存区。双击脚本只会拉取，像素去重和移动由归档命令执行。

## USB 拉取

~~~powershell
python pc/pull.py --list
python pc/pull.py --dest 'E:\projects\PhotoExport'
python pc/pull.py --dest 'E:\projects\PhotoExport' --app 完整的重签名AppID
~~~

| 手机容器目录 | 电脑暂存位置 |
| --- | --- |
| Documents/导入 | 暂存根目录 |
| Documents/Inbox | Inbox/ |
| Library/Application Support/PhotoExport/photos | photos/ |
| 旧容器中的 Documents/photos | photos/ |

USB 直接列出容器目录。每个文件先写到同目录的临时文件，长度核对通过后才使用正式名称。拔线或锁屏后可重跑；同名、同大小且修改时间一致的文件会跳过。USB 文件长度检查用于发现截断，断点跳过依赖设备元数据。归档时的 SHA-256 核对覆盖电脑暂存到归档目录这一段。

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
