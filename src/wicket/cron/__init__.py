"""The cron jobs: ``python -m wicket.cron``, the schedule an installed wicket owns.

Each job's switch and time are its own file, ``~/.config/wicket/cronjobs/<job>``; this noun
lists them, writes wicket's one block of the user crontab, and runs a job when cron calls it.
"""
