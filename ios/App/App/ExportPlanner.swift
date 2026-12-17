import Foundation

/// 暂存目录使用原片的 EXIF 或 QuickTime 日期，缺失时用文件时间。
enum DateSource: String {
    case creation = "creation"   // 相册拍摄时间
    case fileTime = "filetime"   // 资源文件修改时间
    case undated = "undated"     // 两者皆无 → UNDATED/
}

/// 纯逻辑，无 UIKit/Photos 依赖，进 L1 swiftc 隔离回归。
enum ExportPlanner {

    /// 归档目录："2026/2026-03-15"；拍摄时间 → 文件时间 → UNDATED 逐级回退。
    static func dateDirectory(creationDate: Date?, fileDate: Date?, calendar: Calendar) -> (String, DateSource) {
        if let date = creationDate { return (directoryString(for: date, calendar: calendar), .creation) }
        if let date = fileDate { return (directoryString(for: date, calendar: calendar), .fileTime) }
        return ("UNDATED", .undated)
    }

    static func directoryString(for date: Date, calendar: Calendar) -> String {
        let components = calendar.dateComponents([.year, .month, .day], from: date)
        guard let year = components.year, let month = components.month, let day = components.day,
              year > 1900, month >= 1, month <= 12, day >= 1, day <= 31 else { return "UNDATED" }
        return String(format: "%04d/%04d-%02d-%02d", year, year, month, day)
    }
}
