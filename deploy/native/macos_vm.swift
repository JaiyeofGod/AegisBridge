// Experimental isolated Linux VM launcher. Media verification is performed by
// the Python host wrapper before this helper is invoked. Never attaches a NIC.
import Foundation
import Darwin
import Virtualization

final class VMDelegate: NSObject, VZVirtualMachineDelegate {
    var guestStatus: Int32 = 1
    func guestDidStop(_ virtualMachine: VZVirtualMachine) { exit(guestStatus) }
    func virtualMachine(_ virtualMachine: VZVirtualMachine, didStopWithError error: Error) {
        FileHandle.standardError.write(Data("Guest stopped with error.\n".utf8))
        exit(1)
    }
}

// One-byte guest completion status. This lane is virtio-only and cannot
// invoke host commands. A missing status is a failure, not a successful boot.
final class GuestStatusBridge: NSObject, VZVirtioSocketListenerDelegate {
    private let delegate: VMDelegate
    private var accepted = false
    init(delegate: VMDelegate) { self.delegate = delegate }
    func listener(_ listener: VZVirtioSocketListener,
                  shouldAcceptNewConnection connection: VZVirtioSocketConnection,
                  from socketDevice: VZVirtioSocketDevice) -> Bool {
        guard !accepted else { return false }
        accepted = true
        DispatchQueue.global(qos: .utility).async {
            let fd = connection.fileDescriptor
            var poller = pollfd(fd: fd, events: Int16(POLLIN), revents: 0)
            var status: UInt8 = 0
            let valid = Darwin.poll(&poller, 1, 3000) > 0 && Darwin.recv(fd, &status, 1, 0) == 1 && (status == 48 || status == 49)
            DispatchQueue.main.async {
                if valid {
                    self.delegate.guestStatus = status == 48 ? 0 : 1
                    var ack: UInt8 = 1
                    var noSignal: Int32 = 1
                    setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &noSignal, socklen_t(MemoryLayout<Int32>.size))
                    _ = Darwin.send(fd, &ack, 1, 0)
                }
                connection.close()
            }
        }
        return true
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
                                LoopbackBridge.forward(client, guest.fileDescriptor)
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

    static func forward(_ client: Int32, _ guest: Int32) {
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

// One guest-initiated TLS connection lane, only to the selected private
// IPv4 address and port 9200. No host listener or arbitrary proxy targets.
final class ReaderBridge: NSObject, VZVirtioSocketListenerDelegate {
    private let slots = DispatchSemaphore(value: 24)
    private let target: in_addr
    init(_ address: String) throws {
        var ip = in_addr()
        guard inet_pton(AF_INET, address, &ip) == 1 else { throw POSIXError(.EINVAL) }
        let n = UInt32(bigEndian: ip.s_addr)
        guard n == 0x7f000001 || (n & 0xff000000) == 0x0a000000 ||
              (n & 0xfff00000) == 0xac100000 || (n & 0xffff0000) == 0xc0a80000
        else { throw POSIXError(.EINVAL) }
        target = ip
    }
    func listener(_ listener: VZVirtioSocketListener,
                  shouldAcceptNewConnection connection: VZVirtioSocketConnection,
                  from socketDevice: VZVirtioSocketDevice) -> Bool {
        guard slots.wait(timeout: .now()) == .success else { return false }
        DispatchQueue.global(qos: .utility).async {
            let fd = Darwin.socket(AF_INET, SOCK_STREAM, 0)
            if fd >= 0 {
                var addr = sockaddr_in()
                addr.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
                addr.sin_family = sa_family_t(AF_INET)
                addr.sin_port = UInt16(9200).bigEndian
                addr.sin_addr = self.target
                // Bounded connect; no DNS, redirects, or alternative target.
                let flags = fcntl(fd, F_GETFL)
                if flags >= 0 && fcntl(fd, F_SETFL, flags | O_NONBLOCK) == 0 {
                    let result = withUnsafePointer(to: &addr) {
                        $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                            Darwin.connect(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size))
                        }
                    }
                    var poller = pollfd(fd: fd, events: Int16(POLLOUT), revents: 0)
                    var error: Int32 = 0
                    var length = socklen_t(MemoryLayout<Int32>.size)
                    if (result == 0 || (errno == EINPROGRESS && Darwin.poll(&poller, 1, 5000) > 0)) &&
                        getsockopt(fd, SOL_SOCKET, SO_ERROR, &error, &length) == 0 && error == 0 &&
                        fcntl(fd, F_SETFL, flags) == 0 {
                        LoopbackBridge.forward(fd, connection.fileDescriptor)
                    }
                }
                Darwin.close(fd)
            }
            DispatchQueue.main.async {
                connection.close()
                self.slots.signal()
            }
        }
        return true
    }
}

// Explicit one-shot guest-to-owner credential display. Separate from the
// HTTP bridge: no host TCP listener, file, stdout/stderr, or serial log.
final class DemoCredentialBridge: NSObject, VZVirtioSocketListenerDelegate {
    private let terminal: FileHandle
    private let recoveryDirectory: URL?
    private var accepted = false

    init(recoveryDirectory: URL? = nil) {
        self.recoveryDirectory = recoveryDirectory
        let fd = Darwin.open("/dev/tty", O_WRONLY | O_NOCTTY | O_CLOEXEC)
        guard fd >= 0, isatty(fd) == 1, isatty(STDIN_FILENO) == 1,
              isatty(STDOUT_FILENO) == 1 else {
            if fd >= 0 { Darwin.close(fd) }
            FileHandle.standardError.write(Data("Demo credential display requires a local terminal.\n".utf8))
            exit(2)
        }
        terminal = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
        super.init()
    }

    static func valid(_ bytes: [UInt8]) -> Bool {
        bytes.count == 64 && bytes.allSatisfy {
            (48...57).contains($0) || (97...102).contains($0)
        }
    }

    func listener(_ listener: VZVirtioSocketListener,
                  shouldAcceptNewConnection connection: VZVirtioSocketConnection,
                  from socketDevice: VZVirtioSocketDevice) -> Bool {
        guard !accepted else { return false }
        accepted = true
        DispatchQueue.global(qos: .utility).async {
            defer { DispatchQueue.main.async { connection.close() } }
            let fd = connection.fileDescriptor
            var noSignal: Int32 = 1
            setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &noSignal, socklen_t(MemoryLayout<Int32>.size))
            var bytes = [UInt8]()
            let deadline = DispatchTime.now().uptimeNanoseconds + 8_000_000_000
            while bytes.count <= 64 {
                guard DispatchTime.now().uptimeNanoseconds < deadline else { return }
                var poller = pollfd(fd: fd, events: Int16(POLLIN), revents: 0)
                guard Darwin.poll(&poller, 1, 1000) > 0 else { return }
                var buffer = [UInt8](repeating: 0, count: 65 - bytes.count)
                let count = buffer.withUnsafeMutableBytes {
                    Darwin.recv(fd, $0.baseAddress, $0.count, 0)
                }
                if count == 0 { break }
                guard count > 0 else { return }
                bytes.append(contentsOf: buffer.prefix(count))
            }
            guard Self.valid(bytes) else { return }
            var message = Data("\nDemo email: amara.okonkwo@aegisbridge.example\nDemo password: ".utf8)
            message.append(contentsOf: bytes)
            message.append(contentsOf: "\nKeep this password private.\n".utf8)
            do {
                if let directory = self.recoveryDirectory {
                    let path = directory.appendingPathComponent("recovery-candidate-" + UUID().uuidString + ".txt").path
                    let keyFD = Darwin.open(path, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0o600)
                    guard keyFD >= 0 else { return }
                    let keyFile = FileHandle(fileDescriptor: keyFD, closeOnDealloc: true)
                    try keyFile.write(contentsOf: Data(bytes + [10]))
                    guard fsync(keyFD) == 0 else { return }
                    try keyFile.close()
                    let dirFD = Darwin.open(directory.path, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC)
                    guard dirFD >= 0 else { return }
                    let synced = fsync(dirFD) == 0
                    Darwin.close(dirFD)
                    guard synced else { return }
                    try self.terminal.write(contentsOf: Data(("Recovery candidate saved privately: " + path + "\nKeep this file offline; candidate is active only after account operation succeeds.\n").utf8))
                } else {
                    try self.terminal.write(contentsOf: message)
                }
                var ack: UInt8 = 1
                _ = Darwin.send(fd, &ack, 1, 0)
            } catch {
                // Never include credential bytes or terminal error details.
                return
            }
        }
        return true
    }
}

let arguments = CommandLine.arguments
guard [4, 5, 6, 8].contains(arguments.count) else {
    print("Usage: native-vm KERNEL INITRD DISK [demo|live] [initial-account | recover-account | show-demo-credentials | reader MEDIA ADDRESS]")
    exit(2)
}
let mode = arguments.count >= 5 ? arguments[4] : "demo"
let initial = arguments.count == 6 && arguments[5] == "initial-account"
let recover = arguments.count == 6 && arguments[5] == "recover-account"
let showDemoCredentials = arguments.count == 6 && arguments[5] == "show-demo-credentials"
let readerEnabled = arguments.count == 8
guard ["demo", "live"].contains(mode),
      arguments.count != 6 || ((initial || recover) && mode == "live") || (showDemoCredentials && mode == "demo"),
      !readerEnabled || (mode == "live" && arguments[5] == "reader") else {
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
loader.commandLine = "root=/dev/vda rw console=hvc0 init=/opt/aegisbridge/deploy/native/guest_init.sh aegis.mode=" + mode + (initial ? " aegis.account=host-interactive" : (recover ? " aegis.account=host-recover" : "")) + (readerEnabled ? " aegis.reader=media" : "") + (showDemoCredentials ? " aegis.demo-credentials=show" : "")
configuration.bootLoader = loader
let attachment = try VZDiskImageStorageDeviceAttachment(
    url: URL(fileURLWithPath: CommandLine.arguments[3]), readOnly: false)
configuration.storageDevices = [VZVirtioBlockDeviceConfiguration(attachment: attachment)]
if readerEnabled {
    let readerDisk = try VZDiskImageStorageDeviceAttachment(
        url: URL(fileURLWithPath: arguments[6]), readOnly: true)
    configuration.storageDevices.append(VZVirtioBlockDeviceConfiguration(attachment: readerDisk))
}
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
let statusListener = VZVirtioSocketListener()
let statusBridge = GuestStatusBridge(delegate: delegate)
statusListener.delegate = statusBridge
socketDevice.setSocketListener(statusListener, forPort: 8792)
let bridge = try LoopbackBridge(device: socketDevice, port: port)
let readerListener = VZVirtioSocketListener()
let readerBridge: ReaderBridge?
if readerEnabled { readerBridge = try ReaderBridge(arguments[7]) } else { readerBridge = nil }
if let remote = readerBridge {
    readerListener.delegate = remote
    socketDevice.setSocketListener(readerListener, forPort: 9200)
}
let credentialListener = VZVirtioSocketListener()
let credentialBridge = showDemoCredentials ? DemoCredentialBridge() :
    ((initial || recover) ? DemoCredentialBridge(recoveryDirectory: URL(fileURLWithPath: arguments[3]).deletingLastPathComponent()) : nil)
if let credentials = credentialBridge {
    credentialListener.delegate = credentials
    socketDevice.setSocketListener(credentialListener, forPort: 8790)
}
// Ctrl-C and SIGTERM request an orderly appliance shutdown. Never stop
// the VM forcibly while the guest may be flushing PostgreSQL or storage.
var stopping = false
var shutdownAttempts = 0
func requestGuestShutdown() {
    shutdownAttempts += 1
    socketDevice.connect(toPort: 8791) { result in
        switch result {
        case .success(let connection):
            var noSignal: Int32 = 1
            setsockopt(connection.fileDescriptor, SOL_SOCKET, SO_NOSIGPIPE, &noSignal, socklen_t(MemoryLayout<Int32>.size))
            let request = Array("AEGIS-STOP\n".utf8)
            let sent = request.withUnsafeBytes { bytes in
                Darwin.write(connection.fileDescriptor, bytes.baseAddress, bytes.count)
            }
            connection.close()
            if sent == request.count { return }
        case .failure:
            break
        }
        if shutdownAttempts < 30 {
            DispatchQueue.main.asyncAfter(deadline: .now() + 1) { requestGuestShutdown() }
        } else {
            FileHandle.standardError.write(Data("Guest shutdown channel unavailable; VM remains running to protect data.\n".utf8))
            stopping = false
            shutdownAttempts = 0
        }
    }
}
let shutdownSignals = [SIGINT, SIGTERM].map { number -> DispatchSourceSignal in
    signal(number, SIG_IGN)
    let source = DispatchSource.makeSignalSource(signal: number, queue: .main)
    source.setEventHandler {
        guard !stopping else { return }
        stopping = true
        print("Requesting graceful native shutdown; wait for the terminal prompt.")
        requestGuestShutdown()
    }
    source.resume()
    return source
}
vm.start { result in
    if case .failure = result {
        FileHandle.standardError.write(Data("VM start failed.\n".utf8))
        exit(1)
    }
    bridge.start()
    print("Native \(mode) UI will be available at http://127.0.0.1:\(port) when guest startup finishes.")
}
withExtendedLifetime((readerListener, readerBridge, credentialListener, credentialBridge, shutdownSignals, statusListener, statusBridge)) { RunLoop.main.run() }
