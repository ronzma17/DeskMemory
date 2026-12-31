// Pin the public installer to the version shown in the changelog.
window.DM_CONFIG = {
  download: "https://github.com/ronzma17/DeskMemory/releases/download/v1.0.12/DeskMemory-Setup.exe",
  beta: false,
  // Set only when the Mac build is available for public download.
  macDownload: "https://github.com/ronzma17/DeskMemory/releases/download/v1.0.12/DeskMemory-1.0.12-macos-arm64.dmg", // Apple silicon
  macIntelDownload: "",
  // Enable only after public listing verification. Private audiences cannot use this link.
  storePublic: true,
  storeId: "9ND8D8X546VZ",
  // 12-14: where people write to us (a Resend inbox)
  support: "support@mydeskmemory.com",
  github: "https://github.com/ronzma17/DeskMemory",
  version: "1.0.12",
};
