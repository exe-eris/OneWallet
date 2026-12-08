package main

import (
 "encoding/json"
 "fmt"
 "os"
 "path/filepath"
 "sort"
 "strings"

 "github.com/syndtr/goleveldb/leveldb"
)

func main() {
 if len(os.Args) < 2 { panic("usage: inspect LEVELDB_DIRECTORY [--json]") }
 real, err := filepath.EvalSymlinks(os.Args[1]); if err != nil { panic(err) }
 if filepath.Base(real) != "db" || !strings.HasPrefix(filepath.Base(filepath.Dir(real)), "wallet-leveldb-read-") { panic("refusing to open live wallet storage; use a temporary snapshot") }
 db, err := leveldb.OpenFile(real, nil); if err != nil { panic(err) }; defer db.Close()
 if len(os.Args) == 3 && os.Args[2] == "--raw-json" {
  result := map[string][]byte{}
  it := db.NewIterator(nil, nil); defer it.Release()
  for it.Next() { result[string(it.Key())] = append([]byte(nil), it.Value()...) }
  if err := it.Error(); err != nil { panic(err) }
  if err := json.NewEncoder(os.Stdout).Encode(result); err != nil { panic(err) }
  return
 }
 if len(os.Args) == 3 && (os.Args[2] == "--metamask-inspect" || os.Args[2] == "--metamask-json") {
  raw, err := db.Get([]byte("data"), nil); if err != nil {
   if os.Args[2] == "--metamask-json" { fmt.Println("null") } else { fmt.Println("no vault") }
   return
  }
  var state map[string]json.RawMessage
  if err := json.Unmarshal(raw, &state); err != nil { panic(err) }
  var keyring map[string]json.RawMessage
  if err := json.Unmarshal(state["KeyringController"], &keyring); err != nil { panic(err) }
  vault := keyring["vault"]
  if len(vault) == 0 || string(vault) == "null" {
   if os.Args[2] == "--metamask-json" { fmt.Println("null") } else { fmt.Println("no vault") }
   return
  }
  var obj map[string]json.RawMessage
  if err := json.Unmarshal(vault, &obj); err != nil {
   var encoded string
   if err := json.Unmarshal(vault, &encoded); err != nil { panic(err) }
   if err := json.Unmarshal([]byte(encoded), &obj); err != nil { panic(err) }
  }
  if os.Args[2] == "--metamask-json" { if err := json.NewEncoder(os.Stdout).Encode(obj); err != nil { panic(err) }; return }
  names := []string{}; for name := range obj { names = append(names, name) }; sort.Strings(names)
  iterations := "unknown"
  var metadata map[string]json.RawMessage
  if json.Unmarshal(obj["keyMetadata"], &metadata) == nil {
   var params map[string]json.RawMessage
   if json.Unmarshal(metadata["params"], &params) == nil { iterations = string(params["iterations"]) }
  }
  fmt.Printf("vault fields=%v iterations=%s bytes=%d\n", names, iterations, len(vault))
  return
 }
 if len(os.Args) == 3 && os.Args[2] == "--meta-inspect" {
  it := db.NewIterator(nil, nil); defer it.Release()
  for it.Next() {
   key := string(it.Key())
   var obj map[string]json.RawMessage
   fields := []string{}
   if json.Unmarshal(it.Value(), &obj) == nil { for k := range obj { fields = append(fields,k) }; sort.Strings(fields) }
   fmt.Printf("key=%q fields=%v bytes=%d\n", key, fields, len(it.Value()))
  }
  if err := it.Error(); err != nil { panic(err) }
  return
 }
 if len(os.Args) == 3 && os.Args[2] == "--json" {
  result := map[string]json.RawMessage{}
  it := db.NewIterator(nil, nil); defer it.Release()
  for it.Next() { k := string(it.Key()); if k == ".phantom-labs.encryption.encryptionKey" || k == ".phantom-labs.vault.secrets" || strings.HasPrefix(k, ".phantom-labs.vault.seed.") || strings.HasPrefix(k, ".phantom-labs.vault.privateKey.") { result[k] = append([]byte(nil), it.Value()...) } }
  if err := it.Error(); err != nil { panic(err) }
  if err := json.NewEncoder(os.Stdout).Encode(result); err != nil { panic(err) }
  return
 }
 it := db.NewIterator(nil, nil); defer it.Release()
 for it.Next() {
  key := string(it.Key())
  if !strings.Contains(key, ".phantom-labs.") { continue }
  var obj map[string]json.RawMessage
  fields := []string{}
  if json.Unmarshal(it.Value(), &obj) == nil { for k := range obj { fields = append(fields,k) }; sort.Strings(fields) }
  fmt.Printf("key=%q fields=%v bytes=%d\n", key, fields, len(it.Value()))
  if strings.Contains(key, "encryption.encryptionKey") || strings.Contains(key, ".vault.seed.") {
   for _, field := range []string{"encryptedKey", "content"} {
    var nested map[string]json.RawMessage
    if json.Unmarshal(obj[field], &nested) == nil { names := []string{}; for name := range nested { names = append(names, name) }; sort.Strings(names); fmt.Printf("  %s fields=%v iterations=%s kdf=%s digest=%s\n", field, names, nested["iterations"], nested["kdf"], nested["digest"]) }
   }
  }
 }
 if err := it.Error(); err != nil { panic(err) }
}
