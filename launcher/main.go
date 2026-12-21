// SnipGallery standalone Windows launcher. No network access or external modules.
package main

import (
    "archive/zip"
    "bytes"
    "crypto/sha256"
    _ "embed"
    "encoding/hex"
    "errors"
    "fmt"
    "io"
    "os"
    "os/exec"
    "path/filepath"
    "strings"
)

//go:embed payload.zip
var payload []byte

func safeName(name string) (string, error) {
    clean := filepath.Clean(filepath.FromSlash(name))
    if name == "" || strings.HasPrefix(name, "/") || strings.Contains(name, "\\") || strings.Contains(name, ":") ||
        filepath.IsAbs(clean) || clean == ".." || strings.HasPrefix(clean, ".." + string(os.PathSeparator)) {
        return "", errors.New("unsafe payload path")
    }
    return clean, nil
}

func verify(root string, files []*zip.File) bool {
    info, err := os.Lstat(root)
    if err != nil || !info.IsDir() || info.Mode() & os.ModeSymlink != 0 { return false }
    for _, f := range files {
        name, err := safeName(f.Name); if err != nil { return false }
        if f.FileInfo().IsDir() { continue }
        path := filepath.Join(root, name)
        info, err := os.Lstat(path)
        if err != nil || !info.Mode().IsRegular() || uint64(info.Size()) != f.UncompressedSize64 { return false }
        actual, err := os.Open(path); if err != nil { return false }
        h1 := sha256.New(); _, err = io.Copy(h1, actual); actual.Close()
        if err != nil { return false }
        original, err := f.Open(); if err != nil { return false }
        h2 := sha256.New(); _, err = io.Copy(h2, original); original.Close()
        if err != nil || !bytes.Equal(h1.Sum(nil), h2.Sum(nil)) { return false }
    }
    return true
}

func unpack(base string) (string, error) {
    archive, err := zip.NewReader(bytes.NewReader(payload), int64(len(payload)))
    if err != nil { return "", err }
    digest := sha256.Sum256(payload)
    root := filepath.Join(base, "program-" + hex.EncodeToString(digest[:8]))
    if verify(root, archive.File) { return root, nil }
    if err = os.MkdirAll(base, 0700); err != nil { return "", err }
    staging, err := os.MkdirTemp(base, "prepare-"); if err != nil { return "", err }
    defer os.RemoveAll(staging)
    for _, f := range archive.File {
        name, err := safeName(f.Name); if err != nil { return "", err }
        if f.FileInfo().IsDir() { continue }
        target := filepath.Join(staging, name)
        if err = os.MkdirAll(filepath.Dir(target), 0700); err != nil { return "", err }
        src, err := f.Open(); if err != nil { return "", err }
        dst, err := os.OpenFile(target, os.O_CREATE | os.O_EXCL | os.O_WRONLY, 0600)
        if err != nil { src.Close(); return "", err }
        _, err = io.Copy(dst, src); src.Close(); closeErr := dst.Close()
        if err != nil { return "", err }; if closeErr != nil { return "", closeErr }
    }
    // Never overwrite a running or user-modified installation.
    if _, err = os.Stat(root); err == nil {
        if verify(root, archive.File) { return root, nil }
        return "", fmt.Errorf("program files changed or are incomplete: %s; close SnipGallery and remove only this program-* directory, then retry", root)
    }
    if err = os.Rename(staging, root); err != nil {
        if verify(root, archive.File) { return root, nil } // concurrent first launch
        return "", err
    }
    return root, nil
}

var prepareCommand = func(cmd *exec.Cmd) {}
var reportError = func(text string) { fmt.Fprintln(os.Stderr, text) }
var setupService func() error

func run() int {
    if len(os.Args) > 1 && os.Args[1] == "--service-setup" && setupService != nil {
        if err := setupService(); err != nil {
            reportError("服务设置失败：" + err.Error())
            return 1
        }
        return 0
    }
    local := os.Getenv("LOCALAPPDATA")
    if local == "" { reportError("无法找到本地应用数据目录。"); return 1 }
    root, err := unpack(filepath.Join(local, "SnipGallery"))
    if err != nil { reportError("无法解包图库程序：" + err.Error()); return 1 }
    script := filepath.Join(root, "app", "main.py")
    args := append([]string{script}, os.Args[1:]...)
    cmd := exec.Command(filepath.Join(root, "runtime", "python.exe"), args...)
    cmd.Dir = root
    // Login must launch the installed EXE, not the versioned Python cache.
    if exe, err := os.Executable(); err == nil {
        cmd.Env = append(os.Environ(), "SNIPGALLERY_EXE="+exe)
    }
    for _, arg := range os.Args[1:] {
        if arg == "--self-test" || arg == "--diagnose" || arg == "--help" {
            cmd.Stdout, cmd.Stderr = os.Stdout, os.Stderr
        }
    }
    prepareCommand(cmd)
    err = cmd.Run()
    if err == nil { return 0 }
    var exit *exec.ExitError
    if errors.As(err, &exit) { return exit.ExitCode() }
    reportError("无法启动内置 Python：" + err.Error())
    return 1
}

func main() {
    os.Exit(run())
}
