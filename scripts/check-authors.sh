#!/usr/bin/env bash
# Confere se autor e committer de cada commit em BASE..HEAD estão em
# .github/allowed-authors.txt. Uso: scripts/check-authors.sh BASE HEAD
set -euo pipefail

if [ $# -ne 2 ]; then
    echo "uso: $0 BASE HEAD" >&2
    exit 2
fi

base=$1
head=$2
allowlist="$(git rev-parse --show-toplevel)/.github/allowed-authors.txt"

allowed=$(sed -e 's/#.*//' -e 's/[[:space:]]//g' "$allowlist" | grep -v '^$' | tr '[:upper:]' '[:lower:]')

is_allowed() {
    grep -qxF "$(printf '%s' "$1" | tr '[:upper:]' '[:lower:]')" <<<"$allowed"
}

fail=0
count=0
while IFS=$'\t' read -r sha author_name author_email committer_name committer_email; do
    count=$((count + 1))
    if ! is_allowed "$author_email"; then
        echo "::error::${sha:0:7}: autor fora da lista: $author_name <$author_email>"
        fail=1
    fi
    if ! is_allowed "$committer_email"; then
        echo "::error::${sha:0:7}: committer fora da lista: $committer_name <$committer_email>"
        fail=1
    fi
done < <(git log --format='%H%x09%an%x09%ae%x09%cn%x09%ce' "$base..$head")

if [ "$fail" -ne 0 ]; then
    echo "Ajuste a autoria dos commits ou, se for o caso, a lista em .github/allowed-authors.txt."
    exit 1
fi
echo "$count commit(s) conferido(s), autoria ok."
