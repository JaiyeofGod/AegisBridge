// Experimental isolated Linux VM launcher. Media verification is performed by
// the Python host wrapper before this helper is invoked. Never attaches a NIC.
import Foundation
import Virtualization

final class VMDelegate: NSObject, VZVirtualMachineDelegate {
    func guestDidStop(_ virtualMachine: VZVirtualMachine) { exit(0) }
    func virtualMachine(_ virtualMachine: VZVirtualMachine, didStopWithError error: Error) {
        FileHandle.standardError.write(Data("Guest stopped with error.\n".utf8))
        exit(1)
    }
}

guard CommandLine.arguments.count == 4 else {
    print("Usage: native-vm KERNEL INITRD DISK")
    exit(2)
}
guard VZVirtualMachine.isSupported else {
    print("Virtualization unavailable on this host.")
    exit(1)
}
let configuration = VZVirtualMachineConfiguration()
configuration.cpuCount = 2
configuration.memorySize = 4 * 1024 * 1024 * 1024
configuration.platform = VZGenericPlatformConfiguration()
let loader = VZLinuxBootLoader(kernelURL: URL(fileURLWithPath: CommandLine.arguments[1]))
loader.initialRamdiskURL = URL(fileURLWithPath: CommandLine.arguments[2])
loader.commandLine = "root=/dev/vda rw console=hvc0 init=/opt/aegisbridge/deploy/native/guest_init.sh"
configuration.bootLoader = loader
let attachment = try VZDiskImageStorageDeviceAttachment(
    url: URL(fileURLWithPath: CommandLine.arguments[3]), readOnly: false)
configuration.storageDevices = [VZVirtioBlockDeviceConfiguration(attachment: attachment)]
let serial = VZVirtioConsoleDeviceSerialPortConfiguration()
serial.attachment = VZFileHandleSerialPortAttachment(
    fileHandleForReading: .standardInput, fileHandleForWriting: .standardOutput)
configuration.serialPorts = [serial]
configuration.entropyDevices = [VZVirtioEntropyDeviceConfiguration()]
try configuration.validate()
let vm = VZVirtualMachine(configuration: configuration)
let delegate = VMDelegate()
vm.delegate = delegate
vm.start { result in
    if case .failure = result {
        FileHandle.standardError.write(Data("VM start failed.\n".utf8))
        exit(1)
    }
}
RunLoop.main.run()
