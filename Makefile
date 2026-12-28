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
