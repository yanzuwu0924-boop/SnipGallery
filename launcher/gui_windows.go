package main

import (
    "fmt"
    "os"
    "os/exec"
    "path/filepath"
    "syscall"
    "unsafe"
)

// The elevated installer must never import code from the user's writable cache.
// Extract a fresh copy under the actual Program Files known folder on the NAS.
func configureService() error {
    var buf [260]uint16
    getFolder := syscall.NewLazyDLL("shell32.dll").NewProc("SHGetFolderPathW")
    hr, _, _ := getFolder.Call(0, 0x26, 0, 0, uintptr(unsafe.Pointer(&buf[0])))
    if hr != 0 { return fmt.Errorf("Program Files: HRESULT %#x", hr) }
    base, err := os.MkdirTemp(syscall.UTF16ToString(buf[:]), "SnipGallery-setup-")
    if err != nil { return err }
    defer os.RemoveAll(base)
    root, err := unpack(base)
    if err != nil { return err }
    args := append([]string{"-I", "-B", filepath.Join(root, "app", "setup_service.py")}, os.Args[2:]...)
    cmd := exec.Command(filepath.Join(root, "runtime", "python.exe"), args...)
    cmd.Dir = root
    prepareCommand(cmd)
    out, err := cmd.CombinedOutput()
    if err != nil { return fmt.Errorf("%s (%v)", out, err) }
    return nil
}

func init() {
    setupService = configureService
    prepareCommand = func(cmd *exec.Cmd) {
        // Run the embedded interpreter without a console window.
        cmd.SysProcAttr = &syscall.SysProcAttr{CreationFlags: 0x08000000} // CREATE_NO_WINDOW
    }
    reportError = func(text string) {
        title, _ := syscall.UTF16PtrFromString("SnipGallery")
        body, _ := syscall.UTF16PtrFromString(text)
        box := syscall.NewLazyDLL("user32.dll").NewProc("MessageBoxW")
        box.Call(0, uintptr(unsafe.Pointer(body)), uintptr(unsafe.Pointer(title)), 0x10)
    }
}
