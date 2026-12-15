// The few things that change when we launch (12-08). Edit here only.
window.DM_CONFIG = {
  // 12-14: Windows installer, downloaded straight from this site.
  // The full link to the .exe. A beta needs its own tag in the link ("latest" skips betas):
  //   https://github.com/ronzma17/DeskMemory/releases/download/v0.3.0-beta.2/DeskMemory-Setup.exe
  // a normal version can use:
  //   https://github.com/ronzma17/DeskMemory/releases/latest/download/DeskMemory-Setup.exe
  // Empty: the page says "download coming soon" instead of the button.
  download: "https://github.com/ronzma17/DeskMemory/releases/download/v0.3.0-beta.2/DeskMemory-Setup.exe",
  // 12-14: true while that download is a beta: the button says "beta", and the page tells
  // people sign-up is invite-only (email support) and how to get past the Windows warning.
  beta: true,
  // Set only when the Mac build is available for public download.
  macDownload: "",
  // 12-14: where people write to us (a Resend inbox)
  support: "support@mydeskmemory.com",
  github: "https://github.com/ronzma17/DeskMemory",
  version: "0.3.0-beta.2",
};
