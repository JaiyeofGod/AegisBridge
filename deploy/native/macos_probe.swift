// Phase 13 host capability check. Does not create or boot a VM.
import Foundation
import Virtualization

#if arch(arm64)
let architecture = "arm64"
#elseif arch(x86_64)
let architecture = "amd64"
#else
let architecture = "unsupported"
#endif

let supported = VZVirtualMachine.isSupported
let response: [String: Any] = [
    "target": "macos/" + architecture,
    "virtualizationSupported": supported,
    "logicalCPUs": ProcessInfo.processInfo.processorCount,
    "physicalMemoryBytes": ProcessInfo.processInfo.physicalMemory
]
let data = try JSONSerialization.data(withJSONObject: response, options: [.sortedKeys])
print(String(decoding: data, as: UTF8.self))
