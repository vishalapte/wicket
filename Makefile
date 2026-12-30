# Makefile — owned root. YOU own this file; racecar never rewrites it.
#
# The canonical racecar build (every standard target + the shape-derived
# variables) lives in racecar.mk, which racecar regenerates for this repo's
# detected shape on `make sync`. `make help` lists every target from both files.
#
# Customize here, never in racecar.mk:
#   - add a project-specific target below the include;
#   - override a canonical recipe by redefining it below (last definition wins);
#   - override a shape variable by setting it with := ABOVE the include
#     (racecar.mk assigns shape vars with ?=, so an earlier := wins).

# shape=src: racecar.mk defaults PKG to SRC (= src), but the package lives at
# src/wicket and racecar.mk cannot know the package name from the layout alone.
# check_cli_commands / coverage need the package dir, so set it here (above the
# include; racecar.mk uses ?= so this := wins).
PKG := src/wicket

# Old-style fixtures (redefined-outer-name, unused-argument) fail lint-tests here: every
# fixture is named apart from the parameter that receives it. Empty overrides racecar.mk's ?=.
TEST_LINT_ADVISORY :=

include racecar.mk

# --- project-specific targets ---
# Otherwise stdlib-only with shape=src; racecar.mk's detected defaults
# (SRC=src, LIB_PYPROJECT=pyproject.toml) are exactly right.

# wicket schedules its own jobs (owner, 2026-12-27: "wicket cron owns it"): `make cron` and
# `make cron-list` are `python -m wicket.cron install --apply` and `list`, which write and read
# wicket's one crontab block from ~/.config/wicket/cronjobs/<job> (`switch = on`, its
# `schedule =` time), racecar's snapshot and syncdata among them. These two recipes replace
# racecar.mk's, so make names them overridden.
cron: ## Write the jobs ~/.config/wicket/cronjobs/ switches on into wicket's crontab block
	$(RC_PYTHON) -m wicket.cron install --apply

cron-list: ## Show each job, on, off or unavailable and why; never touches crontab
	@$(RC_PYTHON) -m wicket.cron list


# The admin page's Jinja comes with the `admin` extra (pyproject), which the tests need; a
# prerequisite here, so racecar.mk's install-dev recipe is kept as it is.
install-dev: install-admin

install-admin: install ## install + the admin page's extra (Jinja): wicket[admin]
	$(RC_PIP) install -q -e '.[admin]'

# Lima runs test-install-linux's throwaway Ubuntu VM on a Mac. Dev only, so it is not in
# scripts/install_system_deps.sh, which plain `make install` runs; Linux tests install.sh natively.
install-dev: dev-system-deps

dev-system-deps: ## Dev-only system dependencies: Lima (limactl) on macOS; nothing on Linux
	@if [ "$$(uname -s)" = Darwin ]; then \
	  if command -v limactl >/dev/null 2>&1; then echo "✓ limactl present ($$(command -v limactl))"; \
	  else echo "→ brew install lima"; brew install lima; fi; \
	fi

# The release build that install.sh and the Homebrew formula install (README.md, "Install"):
# dist/wicket-<os>-<arch>.tar.gz and its .sha256, built from HEAD. PLATFORMS names any of
# darwin-arm64 darwin-amd64 linux-arm64 linux-amd64; empty, the platform make runs on.
PLATFORMS ?=

dist: ## Build dist/wicket-<os>-<arch>.tar.gz + .sha256 from HEAD (PLATFORMS="linux-arm64 ..."; default: this one)
	sh scripts/dist.sh $(PLATFORMS)

test-install-linux: ## Run install.sh on linux-arm64 and linux-amd64 in a throwaway Lima VM (macOS)
	sh scripts/test_install_linux.sh

# The code points Python's case rules take for each character, which filter's prefilter reads
# from src/wicket/case-table.json at import instead of scanning every code point at each start.
# tests/test_casetable.py fails when the running Python's case rules differ from the file.
case-table: ## Rewrite src/wicket/case-table.json from this Python's str.lower and str.upper
	$(RC_PYTHON) -c 'from wicket.casetable import write; write()'

.PHONY: dev-system-deps dist test-install-linux case-table
