package main

import (
    "os/exec"
    "syscall"
    "unsafe"
)

func init() {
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
