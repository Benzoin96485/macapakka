#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"

# Use TeX Live on PATH, or the standard MacTeX installation.
if command -v latexmk >/dev/null 2>&1; then
    report_latexmk="$(command -v latexmk)"
elif [[ -x /Library/TeX/texbin/latexmk ]]; then
    export PATH="/Library/TeX/texbin:$PATH"
    report_latexmk=/Library/TeX/texbin/latexmk
else
    echo "Install TeX Live or MacTeX with latexmk to compile this report." >&2
    exit 1
fi

mkdir -p build/latex
"$report_latexmk" -pdf -interaction=nonstopmode -halt-on-error -synctex=1 \
    -outdir=build/latex research_proposal.tex
cp build/latex/research_proposal.pdf research_proposal.pdf
printf 'PDF: %s/research_proposal.pdf\n' "$PWD"
