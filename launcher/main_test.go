package main

import (
    "archive/zip"
    "bytes"
    "os"
    "path/filepath"
    "testing"
)

func TestSafeName(t *testing.T) {
    for _, name := range []string{"../escape", "/absolute", "C:/Windows/file", "..\\escape", ""} {
        if _, err := safeName(name); err == nil { t.Fatalf("accepted %q", name) }
    }
    if _, err := safeName("app/main.py"); err != nil { t.Fatal(err) }
}

func TestUnpackVerifyAndTamper(t *testing.T) {
    base := t.TempDir()
    root, err := unpack(base); if err != nil { t.Fatal(err) }
    archive, err := zip.NewReader(bytes.NewReader(payload), int64(len(payload)))
    if err != nil { t.Fatal(err) }
    if !verify(root, archive.File) { t.Fatal("extracted payload failed verification") }
    again, err := unpack(base); if err != nil || root != again { t.Fatal("second launch failed", err) }
    path := filepath.Join(root, "app", "main.py")
    if err = os.WriteFile(path, []byte("tampered"), 0600); err != nil { t.Fatal(err) }
    if _, err = unpack(base); err == nil { t.Fatal("tampered runtime was accepted") }
}
