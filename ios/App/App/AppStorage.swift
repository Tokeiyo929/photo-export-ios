import Foundation

/// 存储布局 v3（2026-11-17）：内部文件全部住 Library/Application Support/PhotoExport
/// （文件 App **看不见**），Documents 里只留用户可见的「导入」文件夹。
/// 用户视角的文件 App 就一个「导入」——手机端目录精简的终点：
///   相册选片 → 分享 → 存储到文件 → On My iPhone/照片无损导出/导入 → 回 App 登记。
/// Inbox/（分享面板直投的系统落点）按系统约定必须在 Documents，只有真用过才会出现。
enum AppStorage {

    static var documentsURL: URL {
        FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]
    }

    /// 内部文件根（photos/ / logs/）
    static var storeURL: URL {
        let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        let dir = base.appendingPathComponent("PhotoExport", isDirectory: true)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir
    }

    /// 用户拖文件进来的文件夹（相册→分享→存储到文件→「导入」）。
    /// bootstrap 就创建：文件 App 里要一直看得见这个空文件夹。
    static var importFolderURL: URL {
        let dir = documentsURL.appendingPathComponent("导入", isDirectory: true)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir
    }

    /// 暂存区：等待电脑拉取的照片（photos/日期/…）。拉完清空，这就是它的全部语义。
    static var stagingURL: URL { storeURL.appendingPathComponent("photos", isDirectory: true) }

    static func prepare() {
        collectYearFolders(root: documentsURL)
        migrateLegacyDocuments()
        collectYearFolders(root: storeURL)
        _ = importFolderURL
    }

    private static func collectYearFolders(root: URL) {
        let fm = FileManager.default
        guard let items = try? fm.contentsOfDirectory(at: root, includingPropertiesForKeys: [.isDirectoryKey]) else { return }
        let years = items.filter { url in
            let name = url.lastPathComponent
            guard name == "UNDATED" || (name.count == 4 && Int(name) != nil) else { return false }
            return (try? url.resourceValues(forKeys: [.isDirectoryKey]))?.isDirectory == true
        }
        if !years.isEmpty {
            let photos = root.appendingPathComponent("photos", isDirectory: true)
            try? fm.createDirectory(at: photos, withIntermediateDirectories: true)
            for year in years {
                try? fm.moveItem(at: year, to: photos.appendingPathComponent(year.lastPathComponent))
            }
        }
        for file in items where !file.hasDirectoryPath {
            let name = file.lastPathComponent
            if name.hasPrefix("share-") || name.hasPrefix("export-log") {
                let logs = SharedIn.logsDirectory(storeURL)
                try? fm.moveItem(at: file, to: logs.appendingPathComponent(name))
            }
        }
    }

    /// 搬运旧容器时保留两边已有的文件，遗留 photos/ 也能由 PC 读取。
    private static func migrateLegacyDocuments() {
        let fm = FileManager.default
        let docs = documentsURL
        let store = storeURL
        var moved: [String] = []
        for name in ["photos", "logs"] {
            let src = docs.appendingPathComponent(name)
            guard fm.fileExists(atPath: src.path) else { continue }
            let dst = store.appendingPathComponent(name)
            guard !fm.fileExists(atPath: dst.path) else { continue }
            if (try? fm.moveItem(at: src, to: dst)) != nil { moved.append(name) }
        }
        // 旧账本归档：不再参与任何流程，留着给历史拉取对账
        let oldManifest = docs.appendingPathComponent("manifest.csv")
        if fm.fileExists(atPath: oldManifest.path) {
            let stamp = Int(Date().timeIntervalSince1970)
            let archive = SharedIn.logsDirectory(store).appendingPathComponent("manifest-archive-\(stamp).csv")
            if (try? fm.moveItem(at: oldManifest, to: archive)) != nil {
                moved.append("manifest.csv")
            }
        }
        if !moved.isEmpty {
            ExportLog.write("MIGRATE4 store=\(store.path) moved=[\(moved.joined(separator: ","))]")
        }
    }
}
