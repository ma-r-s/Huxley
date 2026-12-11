// swift-tools-version: 6.2
// HuxleyKit: everything in the watch app that can be tested on the Mac
// (`swift test`): the wire protocol, the talk state machine, captions, audio framing.
import PackageDescription

let package = Package(
    name: "HuxleyKit",
    platforms: [.watchOS(.v26), .macOS(.v15)],
    products: [
        .library(name: "HuxleyKit", targets: ["HuxleyKit"])
    ],
    targets: [
        .target(name: "HuxleyKit"),
        .testTarget(name: "HuxleyKitTests", dependencies: ["HuxleyKit"]),
    ]
)
