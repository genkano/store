#!/bin/sh
# Installe ce qui contrôle une extension : Genkano pour la charger, cargo-audit pour ses dépendances.
set -eu
version=0.22.0
name=cargo-audit-x86_64-unknown-linux-musl-v$version
folder=$(mktemp -d)
curl -sSfL -o "$folder/audit.tgz" "https://github.com/rustsec/rustsec/releases/download/cargo-audit%2Fv$version/$name.tgz"
echo "0ea7a15f67d5007af5bd18f89be38a90ebd004f149dc36ebfab0aedba24cbb4f  $folder/audit.tgz" | sha256sum -c --quiet
tar -xzf "$folder/audit.tgz" -C "$folder"
mkdir -p "$HOME/.cargo/bin"
cp "$folder/$name/cargo-audit" "$HOME/.cargo/bin/"
rm -r "$folder"
cargo install --quiet --locked --debug --git https://github.com/Genkano/genkano \
    --tag "$(cat "$(dirname "$0")/genkano-version")" genkano-extension --bin publish-extensions
