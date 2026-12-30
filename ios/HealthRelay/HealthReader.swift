import Foundation
import HealthKit

enum Metric: String, Codable, CaseIterable, Sendable {
    case sleep, steps, activeEnergy = "active_energy", workout
    case restingHeartRate = "resting_heart_rate", hrv, heartRate = "heart_rate"

    var label: String {
        switch self {
        case .sleep: "Sleep stages"
        case .steps: "Steps"
        case .activeEnergy: "Active energy"
        case .workout: "Workouts"
        case .restingHeartRate: "Resting heart rate"
        case .hrv: "Heart rate variability"
        case .heartRate: "Heart rate"
        }
    }

    var sampleType: HKSampleType {
        switch self {
        case .sleep: HKCategoryType(.sleepAnalysis)
        case .steps: HKQuantityType(.stepCount)
        case .activeEnergy: HKQuantityType(.activeEnergyBurned)
        case .workout: HKWorkoutType.workoutType()
        case .restingHeartRate: HKQuantityType(.restingHeartRate)
        case .hrv: HKQuantityType(.heartRateVariabilitySDNN)
        case .heartRate: HKQuantityType(.heartRate)
        }
    }
}

struct Snapshot: Encodable {
    struct Record: Encodable {
        enum Value: Encodable {
            case number(Double), text(String)
            func encode(to encoder: Encoder) throws {
                var box = encoder.singleValueContainer()
                switch self {
                case let .number(n): try box.encode(n)
                case let .text(s): try box.encode(s)
                }
            }
        }

        let metric: Metric
        let start: Date
        let end: Date
        let source: String
        let value: Value
        var durationSeconds: Double?
    }

    let version = 1
    let generatedAt: Date
    let from: Date
    let metrics: [Metric]
    var records: [Record] = []

    func encoded(zone: TimeZone = .current) throws -> Data {
        guard !records.isEmpty else { throw RelayError.empty }
        guard records.count <= 100_000 else { throw RelayError.tooLarge }
        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        let style = Date.ISO8601FormatStyle(timeZoneSeparator: .colon, timeZone: zone)
        encoder.dateEncodingStrategy = .custom { date, encoder in
            var value = encoder.singleValueContainer()
            try value.encode(date.formatted(style))
        }
        let bytes = try encoder.encode(self)
        guard bytes.count <= 16 * 1024 * 1024 else { throw RelayError.tooLarge }
        return bytes
    }
}

struct HealthReader {
    private let store: HKHealthStore
    init() throws {
        guard HKHealthStore.isHealthDataAvailable() else { throw RelayError.healthUnavailable }
        store = HKHealthStore()
    }

    func authorize(_ selected: Set<Metric>) async throws {
        let types = Set<HKObjectType>(selected.map(\.sampleType))
        try await store.requestAuthorization(toShare: [], read: types)
    }

    func read(_ selected: Set<Metric>) async throws -> Snapshot {
        let calendar = Calendar.current
        let now = Date()
        guard let start = calendar.date(byAdding: .day, value: -30, to: calendar.startOfDay(for: now))
        else { throw RelayError.healthUnavailable }
        let filter = HKQuery.predicateForSamples(withStart: start, end: now, options: .strictStartDate)
        let metrics = Metric.allCases.filter(selected.contains)
        var result = Snapshot(generatedAt: now, from: start, metrics: metrics)
        for metric in metrics {
            try Task.checkCancellation()
            if metric == .steps || metric == .activeEnergy {
                result.records += try await dailyTotals(metric, start: start, now: now, predicate: filter)
            } else {
                let remaining = 100_000 - result.records.count
                let samples = try await samples(for: metric, predicate: filter, limit: remaining + 1)
                guard samples.count <= remaining else { throw RelayError.tooLarge }
                for sample in samples where sample.startDate >= start && sample.endDate <= now {
                    if let record = try Self.record(sample, metric: metric) {
                        result.records.append(record)
                    }
                }
            }
            guard result.records.count <= 100_000 else { throw RelayError.tooLarge }
        }
        return result
    }

    /// Let HealthKit combine overlapping sources instead of adding watch and phone samples.
    private func dailyTotals(_ metric: Metric, start: Date, now: Date, predicate: NSPredicate)
    async throws -> [Snapshot.Record] {
        let type = HKQuantityType(metric == .steps ? .stepCount : .activeEnergyBurned)
        let unit: HKUnit = metric == .steps ? .count() : .kilocalorie()
        let query = HKStatisticsCollectionQueryDescriptor(
            predicate: .quantitySample(type: type, predicate: predicate),
            options: .cumulativeSum, anchorDate: start, intervalComponents: DateComponents(day: 1)
        )
        let totals = try await query.result(for: store)
        return totals.statistics().compactMap { day in
            guard day.startDate >= start, day.startDate < now, let sum = day.sumQuantity() else {
                return nil
            }
            return Snapshot.Record(metric: metric, start: day.startDate, end: min(day.endDate, now),
                                   source: "Apple Health", value: .number(sum.doubleValue(for: unit)))
        }
    }

    private func samples(for metric: Metric, predicate: NSPredicate, limit: Int) async throws -> [HKSample] {
        switch metric {
        case .sleep:
            let query = HKSampleQueryDescriptor(
                predicates: [.categorySample(type: HKCategoryType(.sleepAnalysis), predicate: predicate)],
                sortDescriptors: [], limit: limit)
            return try await query.result(for: store)
        case .workout:
            let query = HKSampleQueryDescriptor(
                predicates: [.workout(predicate)], sortDescriptors: [], limit: limit)
            return try await query.result(for: store)
        default:
            guard let type = metric.sampleType as? HKQuantityType else { throw RelayError.healthUnavailable }
            let query = HKSampleQueryDescriptor(
                predicates: [.quantitySample(type: type, predicate: predicate)], sortDescriptors: [], limit: limit)
            return try await query.result(for: store)
        }
    }

    static func record(_ sample: HKSample, metric: Metric) throws -> Snapshot.Record? {
        let value: Snapshot.Record.Value
        var duration: Double?
        switch sample {
        case let sleep as HKCategorySample:
            guard let stage = HKCategoryValueSleepAnalysis(rawValue: sleep.value) else { return nil }
            switch stage {
            case .inBed: value = .text("in_bed")
            case .awake: value = .text("awake")
            case .asleepCore: value = .text("core")
            case .asleepDeep: value = .text("deep")
            case .asleepREM: value = .text("rem")
            case .asleepUnspecified: value = .text("asleep")
            @unknown default: return nil
            }
        case let workout as HKWorkout:
            value = .text(activity(workout.workoutActivityType))
            duration = workout.duration
        case let reading as HKQuantitySample:
            let unit: HKUnit = metric == .hrv ? .secondUnit(with: .milli) : .count().unitDivided(by: .minute())
            value = .number(reading.quantity.doubleValue(for: unit))
        default: throw RelayError.healthUnavailable
        }
        // Never send device identifiers, route coordinates or HealthKit metadata.
        let name = sample.sourceRevision.source.name.trimmingCharacters(in: .whitespacesAndNewlines)
        let invalid = CharacterSet.controlCharacters.union(.newlines)
        let clean = name.unicodeScalars.filter { !invalid.contains($0) }
        let source = String(String.UnicodeScalarView(clean.prefix(256)))
        return Snapshot.Record(metric: metric, start: sample.startDate, end: sample.endDate,
                               source: source.isEmpty ? "Unknown source" : source,
                               value: value, durationSeconds: duration)
    }

    static func activity(_ activity: HKWorkoutActivityType) -> String {
        switch activity {
        case .walking: "Walking"
        case .running: "Running"
        case .cycling: "Cycling"
        case .hiking: "Hiking"
        case .swimming: "Swimming"
        case .yoga: "Yoga"
        case .pilates: "Pilates"
        case .basketball: "Basketball"
        case .badminton: "Badminton"
        case .tennis: "Tennis"
        case .soccer: "Soccer"
        case .traditionalStrengthTraining: "TraditionalStrengthTraining"
        case .functionalStrengthTraining: "FunctionalStrengthTraining"
        case .highIntensityIntervalTraining: "HighIntensityIntervalTraining"
        case .coreTraining: "CoreTraining"
        case .elliptical: "Elliptical"
        case .rowing: "Rowing"
        case .dance: "Dance"
        case .mixedCardio: "MixedCardio"
        case .other: "Other"
        default: "Activity \(activity.rawValue)"
        }
    }
}
