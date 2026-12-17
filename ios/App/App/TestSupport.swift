import Foundation

struct TestOutcome {
    let name: String
    let passed: Bool
    let detail: String
}

/// 纯 Foundation 自测：被 tests/CoreTests.swift（L1 swiftc 隔离）
/// 和 App 内 -autoTest 共用。只测纯逻辑，不碰相册。
enum TestSupport {

    static func runSelfTests() -> [TestOutcome] {
        var outcomes: [TestOutcome] = []
        func record(_ name: String, _ body: () throws -> Void) {
            do {
                try body()
                outcomes.append(TestOutcome(name: name, passed: true, detail: ""))
            } catch {
                outcomes.append(TestOutcome(name: name, passed: false, detail: String(describing: error)))
            }
        }
        func require(_ condition: Bool, _ message: String) throws {
            guard condition else { throw NSError(domain: "TestSupport", code: 1,
                                                userInfo: [NSLocalizedDescriptionKey: message]) }
        }
        // MARK: 日期归档

        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(identifier: "Asia/Shanghai")!
        func date(_ y: Int, _ m: Int, _ d: Int) -> Date {
            calendar.date(from: DateComponents(year: y, month: m, day: d, hour: 10, minute: 30))!
        }

        record("日期目录: 拍摄时间格式 yyyy/yyyy-MM-dd") {
            let result = ExportPlanner.dateDirectory(creationDate: date(2026, 3, 15),
                                                     fileDate: nil, calendar: calendar)
            try require(result.0 == "2026/2026-03-15", "得到 \(result.0)")
            try require(result.1 == .creation, "来源应为 creation，得到 \(result.1)")
        }
        record("日期目录: 跨年月日补零") {
            let result = ExportPlanner.dateDirectory(creationDate: date(1999, 1, 2),
                                                     fileDate: nil, calendar: calendar)
            try require(result.0 == "1999/1999-01-02", "得到 \(result.0)")
        }
        record("日期目录: 无拍摄时间回退文件时间") {
            let result = ExportPlanner.dateDirectory(creationDate: nil,
                                                     fileDate: date(2025, 12, 31), calendar: calendar)
            try require(result.0 == "2025/2025-12-31" && result.1 == .fileTime, "得到 \(result.0)/\(result.1)")
        }
        record("日期目录: 全无 → UNDATED") {
            let result = ExportPlanner.dateDirectory(creationDate: nil, fileDate: nil, calendar: calendar)
            try require(result.0 == "UNDATED" && result.1 == .undated, "得到 \(result.0)/\(result.1)")
        }
        record("日期目录: 异常年份守卫") {
            try require(ExportPlanner.directoryString(for: date(1800, 5, 5), calendar: calendar) == "UNDATED",
                        "1800 年应判为异常")
        }

        return outcomes
    }
}
