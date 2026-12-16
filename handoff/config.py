"""Every tunable lives here."""

ROOT_ENV = "HANDOFF_ROOT"
DEFAULT_ROOT = "~/.claude/handoff"

RETENTION_DAYS = 90
HISTORY_MAX_FILES = 200
INDEX_MAX_LINES = 200

INJECT_CAP = 9000  # chars printed by SessionStart (platform replaces output over 10,000)
STEERING_CAP = 6000  # chars printed by PreCompact (platform cap 10,000)
ASK_STEER_CAP = 300  # chars of one ask in the steering text
ASK_RECORD_CAP = 2000  # chars of one ask kept in a record (full text stays in asks.json)
ASK_INDEX_CAP = 80
NEXT_INDEX_CAP = 100
ASSESSMENT_CAP = 400
SUMMARY_RAW_CAP = 6000  # used only when the summary has none of the requested sections
DIRTY_LIST = 20
EDITED_LIST = 30

LOCK_DEADLINE = 2.0  # seconds
GIT_TIMEOUT = 2.0  # seconds per git call
GIT_BUDGET = 6.0  # seconds for all git calls of one hook run

LOG_MAX_BYTES = 1_000_000
POST_IDS_KEPT = 20

# phase 2: end-of-session update
END_MODEL_ENV = "HANDOFF_END_MODEL"  # model name, or "off"
END_MODEL_DEFAULT = "haiku"
WORKER_ENV = "HANDOFF_WORKER"  # "1" inside the worker (loop guard)
CLAUDE_BIN_ENV = "HANDOFF_CLAUDE_BIN"
WORKER_TIMEOUT = 240  # seconds for the claude call
WORKER_INPUT_CAP = 600_000  # chars of transcript text sent to the model
END_PENDING_MAX_AGE = 600  # seconds a marker counts as "still running"
FIELD_WORDS = 15
STATUS_WORDS = 20
DRIFT_FILES = 10
DRIFT_GIT_BUDGET = 2.0
CLEAR_LOCK_DEADLINE = 0.5

# fix round
ARCHIVE_MAX_LINES = 2000
SESSION_MOVE_DAYS = 30  # other sessions' files older than this move to history
ASK_PROMPT_CAP = 4000  # one ask in the worker prompt
NEEDS_ITEM_CAP = 300
NEEDS_MAX = 10
DECISIONS_MAX = 30
TASKS_MAX = 60
RERUN_MAX = 2
STATE_VERSION = 3
