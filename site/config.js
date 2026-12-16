// The few things that change when we launch (12-08). Edit here only.
window.DM_CONFIG = {
  // 12-14: Windows installer, downloaded straight from this site.
  // The full link to the .exe. A beta needs its own tag in the link ("latest" skips betas):
  //   https://github.com/ronzma17/DeskMemory/releases/download/v0.3.0-beta.3/DeskMemory-Setup.exe
  // a normal version can use:
  //   https://github.com/ronzma17/DeskMemory/releases/latest/download/DeskMemory-Setup.exe
  // Empty: the page says "download coming soon" instead of the button.
  download: "https://github.com/ronzma17/DeskMemory/releases/download/v0.3.0-beta.3/DeskMemory-Setup.exe",
  // Keep the beta label until the stable installer has been verified.
  beta: true,
  // Set only when the Mac build is available for public download.
  macDownload: "", // Apple silicon
  macIntelDownload: "",
  // Enable only after public listing verification. Private audiences cannot use this link.
  storePublic: false,
  storeId: "9ND8D8X546VZ",
  // 12-14: where people write to us (a Resend inbox)
  support: "support@mydeskmemory.com",
  github: "https://github.com/ronzma17/DeskMemory",
  version: "0.3.0-beta.3",
};
