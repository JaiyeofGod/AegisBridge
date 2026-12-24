// Experimental isolated Linux VM launcher. Media verification is performed by
// the Python host wrapper before this helper is invoked. Never attaches a NIC.
import Foundation
import Darwin
import Virtualization

final class VMDelegate: NSObject, VZVirtualMachineDelegate {
    func guestDidStop(_ virtualMachine: VZVirtualMachine) { exit(0) }
    func virtualMachine(_ virtualMachine: VZVirtualMachine, didStopWithError error: Error) {
        FileHandle.standardError.write(Data("Guest stopped with error.\n".utf8))
        exit(1)
    }
}

// The host listener never binds to LAN interfaces; the only destination is
// the guest's fixed mode UI port. No data is inspected or written to disk.
final class LoopbackBridge {
    private let listener: Int32
    private let slots = DispatchSemaphore(value: 24)
    private let device: VZVirtioSocketDevice
    private let port: UInt16

    init(device: VZVirtioSocketDevice, port: UInt16) throws {
        self.port = port
        self.device = device
        listener = Darwin.socket(AF_INET, SOCK_STREAM, 0)
        guard listener >= 0 else { throw POSIXError(.EIO) }
        var addr = sockaddr_in()
        addr.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        addr.sin_family = sa_family_t(AF_INET)
        addr.sin_port = in_port_t(port).bigEndian
        addr.sin_addr = in_addr(s_addr: inet_addr("127.0.0.1"))
        let status = withUnsafePointer(to: &addr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                Darwin.bind(listener, $0, socklen_t(MemoryLayout<sockaddr_in>.size))
            }
        }
        guard status == 0, Darwin.listen(listener, 24) == 0 else {
            Darwin.close(listener)
            throw POSIXError(.EADDRINUSE)
        }
    }

    func start() {
        DispatchQueue.global(qos: .utility).async {
            while true {
                let client = Darwin.accept(self.listener, nil, nil)
                if client < 0 { return }
                if self.slots.wait(timeout: .now()) != .success {
                    Darwin.close(client)
                    continue
                }
                DispatchQueue.main.async {
                    self.device.connect(toPort: UInt32(self.port)) { result in
                        switch result {
                        case .success(let guest):
                            DispatchQueue.global(qos: .utility).async {
                                self.forward(client, guest.fileDescriptor)
                                Darwin.close(client)
                                DispatchQueue.main.async {
                                    guest.close()
                                    self.slots.signal()
                                }
                            }
                        case .failure:
                            Darwin.close(client)
                            self.slots.signal()
                        }
                    }
                }
            }
        }
    }

    private func forward(_ client: Int32, _ guest: Int32) {
        var noSignal: Int32 = 1
        var timeout = timeval(tv_sec: 30, tv_usec: 0)
        for fd in [client, guest] {
            setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &noSignal, socklen_t(MemoryLayout<Int32>.size))
            setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &timeout, socklen_t(MemoryLayout<timeval>.size))
        }
        var descriptors = [pollfd(fd: client, events: Int16(POLLIN), revents: 0),
                           pollfd(fd: guest, events: Int16(POLLIN), revents: 0)]
        var buffer = [UInt8](repeating: 0, count: 65536)
        while descriptors.contains(where: { $0.fd >= 0 }) {
            let ready = descriptors.withUnsafeMutableBufferPointer {
                Darwin.poll($0.baseAddress, nfds_t($0.count), 120000)
            }
            if ready <= 0 { return }
            for i in 0..<2 where descriptors[i].fd >= 0 && descriptors[i].revents != 0 {
                let source = descriptors[i].fd
                let destination = i == 0 ? guest : client
                let count = buffer.withUnsafeMutableBytes { Darwin.recv(source, $0.baseAddress, $0.count, 0) }
                if count <= 0 {
                    descriptors[i].fd = -1
                    Darwin.shutdown(destination, SHUT_WR)
                    continue
                }
                var offset = 0
                while offset < count {
                    let sent = buffer.withUnsafeBytes {
                        Darwin.send(destination, $0.baseAddress!.advanced(by: offset), count - offset, 0)
                    }
                    if sent <= 0 { return }
                    offset += sent
                }
            }
        }
    }
}

guard (4...6).contains(CommandLine.arguments.count) else {
    print("Usage: native-vm KERNEL INITRD DISK [demo|live] [initial-account]")
    exit(2)
}
let mode = CommandLine.arguments.count >= 5 ? CommandLine.arguments[4] : "demo"
let initial = CommandLine.arguments.count == 6
guard ["demo", "live"].contains(mode),
      !initial || (mode == "live" && CommandLine.arguments[5] == "initial-account") else {
    print("Unsupported native boot mode.")
    exit(2)
}
let port: UInt16 = mode == "live" ? 8788 : 8787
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
loader.commandLine = "root=/dev/vda rw console=hvc0 init=/opt/aegisbridge/deploy/native/guest_init.sh aegis.mode=" + mode + (initial ? " aegis.account=interactive" : "")
configuration.bootLoader = loader
let attachment = try VZDiskImageStorageDeviceAttachment(
    url: URL(fileURLWithPath: CommandLine.arguments[3]), readOnly: false)
configuration.storageDevices = [VZVirtioBlockDeviceConfiguration(attachment: attachment)]
let serial = VZVirtioConsoleDeviceSerialPortConfiguration()
serial.attachment = VZFileHandleSerialPortAttachment(
    fileHandleForReading: .standardInput, fileHandleForWriting: .standardOutput)
configuration.serialPorts = [serial]
configuration.entropyDevices = [VZVirtioEntropyDeviceConfiguration()]
configuration.socketDevices = [VZVirtioSocketDeviceConfiguration()]
try configuration.validate()
let vm = VZVirtualMachine(configuration: configuration)
let delegate = VMDelegate()
vm.delegate = delegate
guard let socketDevice = vm.socketDevices.first as? VZVirtioSocketDevice else {
    print("Virtual socket unavailable.")
    exit(1)
}
let bridge = try LoopbackBridge(device: socketDevice, port: port)
vm.start { result in
    if case .failure = result {
        FileHandle.standardError.write(Data("VM start failed.\n".utf8))
        exit(1)
    }
    bridge.start()
    print("Native \(mode) UI will be available at http://127.0.0.1:\(port) when guest startup finishes.")
}
RunLoop.main.run()
