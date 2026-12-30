#if os(iOS)
import SwiftUI
import VisionKit
import Vision
import AVFoundation

/// Scans QR payloads on the device. The app only receives decoded text.
struct CodeScanner: UIViewControllerRepresentable {
    let completion: (String?) -> Void

    static var supported: Bool { DataScannerViewController.isSupported }

    static func requestCamera() async -> Bool {
        let allowed = await AVCaptureDevice.requestAccess(for: .video)
        return allowed && DataScannerViewController.isAvailable
    }

    func makeCoordinator() -> Coordinator { Coordinator(completion) }

    func makeUIViewController(context: Context) -> DataScannerViewController {
        let scanner = DataScannerViewController(
            recognizedDataTypes: [.barcode(symbologies: [.qr])],
            recognizesMultipleItems: false, isHighlightingEnabled: true
        )
        scanner.delegate = context.coordinator
        Task { @MainActor [weak scanner, weak coordinator = context.coordinator] in
            guard let scanner, let coordinator, coordinator.completion != nil else { return }
            guard DataScannerViewController.isAvailable else {
                coordinator.finish(nil)
                return
            }
            do { try scanner.startScanning() }
            catch { coordinator.finish(nil) }
        }
        return scanner
    }

    func updateUIViewController(_ scanner: DataScannerViewController, context: Context) {}

    static func dismantleUIViewController(_ scanner: DataScannerViewController, coordinator: Coordinator) {
        coordinator.completion = nil
        scanner.stopScanning()
    }

    @MainActor
    final class Coordinator: NSObject, DataScannerViewControllerDelegate {
        var completion: ((String?) -> Void)?

        init(_ handler: @escaping (String?) -> Void) { completion = handler }

        func finish(_ result: String?) {
            completion?(result)
            completion = nil
        }

        func dataScanner(_ dataScanner: DataScannerViewController, didAdd addedItems: [RecognizedItem],
                         allItems: [RecognizedItem]) {
            for item in addedItems {
                if case .barcode(let barcode) = item, let code = barcode.payloadStringValue {
                    dataScanner.stopScanning()
                    finish(code)
                    return
                }
            }
        }

        func dataScanner(_ dataScanner: DataScannerViewController,
                         becameUnavailableWithError error: DataScannerViewController.ScanningUnavailable) {
            finish(nil)
        }
    }
}
#endif
