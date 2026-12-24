# The commands docs/hacking.md lists, by name: make help shows them.
#
#   make run FILE=experiments/01-power.msp [ARGS="..."]
#   make repl [SESSION=session.img]
#   make test                     every harness (tests/all.py)
#   make docs lsp-install         docs/std.md, then the VS Code extension
#
# ./eb builds the native program itself when its sources change; `build`
# only makes that happen without running a program.

SHELL := bash
EB := ./eb
PY := python3
VSCODE := tools/vscode-ella
GRAMMAR := tools/tree-sitter-ella
VSIX = $(VSCODE)/ella-$(shell node -p "require('./$(VSCODE)/package.json').version").vsix
EMPTY := build/empty.ella

.DEFAULT_GOAL := help
.PHONY: help build self run repl check fmt fmt-check test test-self test-fresh golden golden-update \
        docs docs-check docs-test md md-check lsp lsp-test lsp-package lsp-install \
        grammar grammar-cli seed stencils release clean

help:  ## this list
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | sed -E 's/:[^#]*## /\t/' | expand -t 16

# ---------------------------------------------------------------- the native program
$(EMPTY):
	@mkdir -p build && : > $@

build: $(EMPTY)  ## build eb0 if its sources changed
	@$(EB) check $(EMPTY)

self: $(EMPTY)  ## build eb1, the native program built by the native program (62)
	@$(EB) --self check $(EMPTY)

run:  ## run FILE (ARGS: the program's own arguments)
	@test -n "$(FILE)" || { echo "usage: make run FILE=file.ella [ARGS=...]"; exit 2; }
	$(EB) $(FILE) $(ARGS)

repl:  ## a REPL (109); SESSION=file.img: restored from it, :save writes it
	$(EB) repl $(SESSION)

check:  ## build FILE without running it (107): its errors
	@test -n "$(FILE)" || { echo "usage: make check FILE=file.ella"; exit 2; }
	$(EB) check $(FILE)

fmt:  ## format FILES in place (106)
	@test -n "$(FILES)" || { echo "usage: make fmt FILES='a.ella b.ella'"; exit 2; }
	$(EB) fmt $(FILES)

fmt-check:  ## name the FILES fmt would change
	@test -n "$(FILES)" || { echo "usage: make fmt-check FILES='a.ella b.ella'"; exit 2; }
	$(EB) fmt --check $(FILES)

release:  ## build/release/eb-VERSION-linux-x86_64.tar.gz (142), which tools/install.sh installs
	@tools/release.sh

seed:  ## refresh bootstrap/eb-seed.c, and check eb0 writes the same seed back
	@$(MAKE) --no-print-directory build
	build/native/eb --seed
	@$(MAKE) --no-print-directory build
	@cp bootstrap/eb-seed.c build/eb-seed.c.before
	build/native/eb --seed
	@cmp -s build/eb-seed.c.before bootstrap/eb-seed.c && echo "the seed is a fixed point" \
	  || { echo "!! eb0 built from the new seed wrote a different seed"; exit 1; }

stencils:  ## rewrite runtime/eb.c's stencils from runtime/stencils.c (122: needs clang and x86-64)
	@mkdir -p build
	clang -O2 -mcmodel=large -fno-pic -fno-pie -ffunction-sections -fno-asynchronous-unwind-tables \
	  -fno-stack-protector -fcf-protection=none -c runtime/stencils.c -o build/stencils.o
	cc -O2 -o build/stencils-gen runtime/stencils-gen.c
	build/stencils-gen build/stencils.o > build/stencils.h
	awk 'FNR == NR { gen = gen $$0 "\n"; next } /^\/\* stencils: end/ { skip = 0 } !skip { print } \
	  /^\/\* stencils: begin/ { printf "%s", gen; skip = 1 }' build/stencils.h runtime/eb.c > build/eb.c.new
	mv build/eb.c.new runtime/eb.c

# ---------------------------------------------------------------- tests
test:  ## every harness, reusing unchanged runs (NAMES: only these)
	$(PY) tests/all.py $(NAMES)

test-self:  ## every harness, self too: after a change to what builds the native program
	$(PY) tests/all.py --self $(NAMES)

test-fresh:  ## every harness, reusing nothing
	$(PY) tests/all.py --fresh $(NAMES)

golden:  ## the experiments vs tests/golden (NN: only these)
	$(PY) tests/golden.py $(NN)

golden-update:  ## rewrite the goldens of NN (all if none)
	$(PY) tests/golden.py $(NN) --update

# ---------------------------------------------------------------- docs
docs: docs/std.md  ## docs/std.md from std.ella's ## comments (108)

docs/std.md: lib/std.ella lib/doc.eb
	$(EB) doc lib/std.ella docs/std.md

docs-check:  ## docs/std.md current, every export documented
	$(EB) doc --check lib/std.ella docs/std.md

docs-test:  ## std.ella's examples
	$(EB) doc --test lib/std.ella

md:  ## Prettier on the Markdown, then markdownlint
	npx prettier --write '**/*.md'
	npx markdownlint-cli2

md-check:  ## the Markdown as Prettier and markdownlint want it, changing nothing
	npx prettier --check '**/*.md'
	npx markdownlint-cli2

# ---------------------------------------------------------------- editors
$(VSCODE)/node_modules: $(VSCODE)/package.json $(VSCODE)/package-lock.json
	cd $(VSCODE) && npm install
	@touch $@

lsp: $(VSCODE)/node_modules  ## the extension and its language server: the parser as wasm, the queries
	cd $(VSCODE) && npm run build

lsp-test: lsp  ## the extension's providers, then its server over LSP (tests/lsp.py)
	cd $(VSCODE) && npm test
	$(PY) tests/lsp.py

lsp-package: $(VSCODE)/node_modules  ## the extension as a .vsix
	cd $(VSCODE) && npm run package

lsp-install: lsp-package  ## the .vsix into VS Code
	code --install-extension $(VSIX)

$(GRAMMAR)/node_modules: $(GRAMMAR)/package.json
	cd $(GRAMMAR) && npm install
	cd $(GRAMMAR)/node_modules/tree-sitter-cli && node install.js   # npm skips its install script
	@touch $@

grammar-cli: $(GRAMMAR)/node_modules  ## the tree-sitter CLI

grammar: $(GRAMMAR)/node_modules  ## src/parser.c from grammar.js, then test/corpus
	cd $(GRAMMAR) && npx tree-sitter generate && npx tree-sitter test

# ----------------------------------------------------------------
clean:  ## what builds and tests made: build/, experiments/build/ (the next run rebuilds eb0)
	rm -rf build experiments/build tests/verify/build
