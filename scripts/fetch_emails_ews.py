#!/usr/bin/env python3
"""
Exchange email backup — EWS-only.

Backs up Exchange / Microsoft 365 emails to the local filesystem in ``.eml``
format. Uses the EWS (Exchange Web Services) protocol exclusively, with
incremental backup via SQLite Message-ID tracking.

Designed to be invoked by ``scripts/pipeline.py``, but works standalone too.

Usage:
    python fetch_emails_ews.py [OPTIONS]
    python fetch_emails_ews.py --help

Examples:
    # Basic backup (incremental)
    python fetch_emails_ews.py

    # Dry-run to test the connection
    python fetch_emails_ews.py --dry-run

    # Full sync (re-download all)
    python fetch_emails_ews.py --full-sync

    # Backup a specific folder only
    python fetch_emails_ews.py --folder Inbox

Performance notes:
    - Batch requests (page_size=200, chunk_size=100)
    - Message-ID SQLite database for O(1) duplicate detection
    - Parallel folder processing (4 workers)
    - SQLite WAL mode for thread-safe parallel writes
    - Dedicated DB writer thread (producer/consumer pattern)
    - Typical full sync: ~20–25 minutes for thousands of mails;
      incremental: ~20 seconds.

Robustness:
    - Message-ID fallback for emails missing the Message-ID header
    - logger.exception() for full stack traces on errors
    - Exit code 1 if any folder fails (CI/cron compatible)
    - SQLite WAL mode for concurrent folder backups

Configuration:
    - Dynamic filename length calculation for Windows path limits (260 chars)
    - Env-controlled SSL verification (``EWS_DISABLE_SSL_VERIFY``, default: enabled)
"""

# Standard Library (alphabetisch)
import argparse
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
import logging
import os
import queue
import re
import sqlite3
import sys
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

# Third-Party
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass  # Will be checked in check_dependencies()

# ===== Constants =====
# Exchange Configuration
EMAIL = os.getenv('EXCHANGE_EMAIL')
USERNAME = os.getenv('EXCHANGE_USERNAME', EMAIL)
SERVER = os.getenv('EXCHANGE_SERVER', 'outlook.office365.com')
PASSWORD = os.getenv('EXCHANGE_PASSWORD')
DOMAIN = os.getenv('EXCHANGE_DOMAIN', '')

# Backup Settings
SCRIPT_DIR = Path(__file__).parent
DEFAULT_BACKUP_PATH = SCRIPT_DIR.parent / 'mails'
BACKUP_PATH = Path(os.getenv('BACKUP_PATH', str(DEFAULT_BACKUP_PATH)))
MAX_SUBJECT_LENGTH = int(os.getenv('MAX_SUBJECT_LENGTH', '50'))

# Timeouts (in seconds)
EWS_TIMEOUT = 30

# System Folder Names (to skip in custom folder enumeration)
SYSTEM_FOLDERS = {
    'Inbox', 'Sent Items', 'Drafts', 'Deleted Items',
    'Junk Email', 'Outbox', 'Calendar', 'Contacts',
    'Tasks', 'Notes', 'Journal'
}

# Logging
logger = logging.getLogger(__name__)

# DB Writer Queue (Producer/Consumer pattern for thread-safe SQLite writes)
db_queue: queue.Queue[tuple[str, str, str] | None] = queue.Queue()

# Global thread-safe set for in-flight message IDs (prevents duplicate downloads)
backed_up_message_ids: set[str] = set()
backed_up_message_ids_lock = threading.Lock()


def check_dependencies() -> bool:
    """
    Check if required dependencies are installed.

    python-dotenv is optional - only needed to load .env file.
    If environment variables are already set, it's not required.

    Returns:
        True if all dependencies available, False otherwise
    """
    import importlib.util

    if importlib.util.find_spec("dotenv") is None:
        logger.warning("python-dotenv not installed - will use existing environment variables")
        logger.warning("If credentials are missing, install with: pip install python-dotenv")

    return True


def validate_credentials() -> bool:
    """
    Validate required environment variables.

    Checks if EXCHANGE_EMAIL and EXCHANGE_PASSWORD are set in .env file.

    Returns:
        True if credentials are valid, False otherwise
    """
    if not EMAIL or not PASSWORD:
        logger.error("EXCHANGE_EMAIL and EXCHANGE_PASSWORD must be set in .env file")
        logger.error("Copy .env.example to .env and fill in your credentials")
        return False
    return True


def sanitize_filename(
    text: str,
    max_length: int | None = None,
    base_path: Path | None = None
) -> str:
    """
    Sanitize text for use as filename.

    Removes invalid characters, replaces spaces with underscores,
    and truncates to maximum length. If base_path is provided,
    calculates max_length dynamically to avoid Windows path limits.

    Args:
        text: Text to sanitize (e.g., email subject)
        max_length: Maximum filename length (default: MAX_SUBJECT_LENGTH)
        base_path: Base directory path for dynamic length calculation

    Returns:
        Safe filename string

    Examples:
        >>> sanitize_filename("Meeting: Q4 Results")
        'Meeting_Q4_Results'
        >>> sanitize_filename("A" * 100, max_length=10)
        'AAAAAAAAAA'
        >>> sanitize_filename("Long subject", base_path=Path("/very/long/path"))
        'Long_subject'  # Truncated based on path length
    """
    # Calculate max_length dynamically if base_path provided
    if max_length is None:
        if base_path is not None:
            # Windows max path: 260 chars, Unix: 4096
            # Reserve space for: path + "/" + date (10) + "_" + subject + ".eml" (4)
            path_overhead = len(str(base_path)) + 1 + 10 + 1 + 4
            max_length = min(255 - path_overhead - 20, MAX_SUBJECT_LENGTH)  # 20 = safety margin
            max_length = max(10, max_length)  # Ensure minimum 10 chars
        else:
            max_length = MAX_SUBJECT_LENGTH

    # Remove/replace invalid characters
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', text)
    # Replace multiple spaces/underscores with single underscore
    text = re.sub(r'[\s_]+', '_', text)
    # Remove leading/trailing underscores
    text = text.strip('_')
    # Truncate to max length
    if len(text) > max_length:
        text = text[:max_length]
    # Ensure not empty
    return text if text else 'no_subject'


def init_metadata_db() -> None:
    """
    Initialize SQLite metadata database for Message-ID tracking.

    Creates .metadata.db in backup directory with schema for tracking
    backed up emails by Message-ID instead of filename.

    This enables O(1) duplicate detection instead of O(n) file globbing.

    Schema:
        emails table:
            - message_id (TEXT PRIMARY KEY): Unique email identifier
            - folder (TEXT): Exchange folder name
            - filename (TEXT): Local .eml filename
            - backed_up_at (TIMESTAMP): Backup timestamp

    Examples:
        >>> init_metadata_db()
        >>> # Creates /path/to/mails/.metadata.db
    """
    db_path = BACKUP_PATH / '.metadata.db'
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()

    # Enable WAL mode for parallel access (thread-safe)
    cursor.execute("PRAGMA journal_mode=WAL")
    cursor.execute("PRAGMA synchronous=NORMAL")

    # Create emails table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS emails (
            message_id TEXT PRIMARY KEY,
            folder TEXT NOT NULL,
            filename TEXT NOT NULL,
            backed_up_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # Create index for faster folder queries
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_folder
        ON emails(folder)
    """)

    conn.commit()
    conn.close()
    logger.debug(f"Initialized metadata database at {db_path}")


def migrate_db_v3_to_v4() -> None:
    """
    Migrate .metadata.db from v3.x to v4.0 schema.

    Changes in v4.0:
    - Add sync_state table for server-side filtering
    - Add idx_folder_timestamp composite index
    - Populate sync_state with existing folders

    Safe to run multiple times (idempotent).
    Uses transactions for atomicity.
    """
    db_path = BACKUP_PATH / '.metadata.db'

    if not db_path.exists():
        logger.debug("No metadata DB found - will create v4.0 schema on first backup")
        return

    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()

    # Get current schema version
    cursor.execute("PRAGMA user_version")
    current_version = cursor.fetchone()[0]

    if current_version >= 4:
        logger.debug(f"DB already at v{current_version}, skipping migration")
        conn.close()
        return

    logger.info("Migrating database from v3.x to v4.0...")

    try:
        cursor.execute("BEGIN TRANSACTION")

        # Add sync_state table for Phase 1 server-side filtering
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS sync_state (
                folder_name TEXT PRIMARY KEY,
                item_sync_state TEXT,
                last_sync_timestamp TIMESTAMP,
                last_sync_method TEXT,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # Add composite index for faster folder+timestamp queries
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_folder_timestamp
            ON emails(folder, backed_up_at)
        """)

        # Populate sync_state from existing emails
        # CRITICAL: Use MAX(backed_up_at) per folder, not global!
        cursor.execute("""
            INSERT OR IGNORE INTO sync_state (folder_name, last_sync_timestamp, last_sync_method)
            SELECT
                folder,
                MAX(backed_up_at) as last_backup,
                'full_scan'
            FROM emails
            GROUP BY folder
        """)

        # Update schema version
        cursor.execute("PRAGMA user_version = 4")
        cursor.execute("COMMIT")

        logger.info("Database migration to v4.0 complete")

    except Exception as e:
        logger.exception(f"Migration failed: {e}")
        cursor.execute("ROLLBACK")
        raise RuntimeError("Database migration failed - backup cancelled") from e
    finally:
        conn.close()


def db_writer() -> None:
    """
    Dedicated DB writer thread for thread-safe SQLite writes.

    Consumes (message_id, folder, filename) tuples from db_queue.
    Uses single persistent connection to avoid lock contention.
    Terminates when receiving None sentinel.

    This implements the Producer/Consumer pattern:
    - Producers: EWS worker threads
    - Consumer: This single DB writer thread
    - Queue: db_queue

    Benefits:
    - No SQLite lock contention (only one writer)
    - No deadlocks (workers never touch DB directly)
    - No lost DB entries (guaranteed sequential writes)
    - WAL mode works optimally
    """
    db_path = BACKUP_PATH / '.metadata.db'
    conn = sqlite3.connect(db_path, timeout=30)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    cursor = conn.cursor()

    try:
        while True:
            item = db_queue.get()
            if item is None:  # Sentinel value = shutdown
                break

            message_id, folder, filename = item
            try:
                cursor.execute(
                    "INSERT OR REPLACE INTO emails (message_id, folder, filename) VALUES (?, ?, ?)",
                    (message_id, folder, filename)
                )
                conn.commit()
            except Exception as e:
                logger.exception(f"DB write failed for {message_id}: {e}")
                conn.rollback()
    finally:
        conn.close()
        logger.debug("DB writer thread terminated")


# PHASE 0: Function removed - no longer needed for EWS
# The global backed_up_message_ids set (loaded at startup) is used instead
# This eliminates per-folder SQLite queries and RAM duplication
#
# Note: The global set (~10k strings = few hundred KB RAM) is NOT a bottleneck.
# O(1) lookup is extremely fast. The real bottleneck is EWS, not RAM.


def get_sync_state(folder_name: str) -> dict | None:
    """
    Get sync state for a folder from SQLite.

    Returns sync state record including last_sync_timestamp for
    server-side filtering (Phase 1).

    Args:
        folder_name: Exchange folder name to query

    Returns:
        Dict with sync state fields or None if not found

    Examples:
        >>> state = get_sync_state('Inbox')
        >>> state['last_sync_timestamp']
        '2025-12-21T10:30:00+00:00'
    """
    db_path = BACKUP_PATH / '.metadata.db'

    if not db_path.exists():
        return None

    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()

    cursor.execute("""
        SELECT folder_name, item_sync_state, last_sync_timestamp, last_sync_method
        FROM sync_state
        WHERE folder_name = ?
    """, (folder_name,))

    row = cursor.fetchone()
    conn.close()

    if not row:
        return None

    return {
        'folder_name': row[0],
        'item_sync_state': row[1],
        'last_sync_timestamp': row[2],
        'last_sync_method': row[3]
    }


def update_sync_state(
    folder_name: str,
    item_sync_state: str | None = None,
    last_sync_timestamp: str | None = None,
    last_sync_method: str = 'datetime_received'
) -> None:
    """
    Update sync state for a folder.

    Stores timestamp for next incremental backup (Phase 1 server-side filtering).

    Args:
        folder_name: Exchange folder name
        item_sync_state: EWS sync token (for Phase 2 sync_items)
        last_sync_timestamp: ISO timestamp of last backup
        last_sync_method: 'datetime_received', 'sync_items', or 'full_scan'

    Examples:
        >>> update_sync_state('Inbox', last_sync_timestamp='2025-12-21T10:30:00+00:00')
    """
    db_path = BACKUP_PATH / '.metadata.db'
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()

    if last_sync_timestamp is None:
        last_sync_timestamp = datetime.now(timezone.utc).isoformat()

    cursor.execute("""
        INSERT INTO sync_state (folder_name, item_sync_state, last_sync_timestamp, last_sync_method)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(folder_name) DO UPDATE SET
            item_sync_state = excluded.item_sync_state,
            last_sync_timestamp = excluded.last_sync_timestamp,
            last_sync_method = excluded.last_sync_method,
            updated_at = CURRENT_TIMESTAMP
    """, (folder_name, item_sync_state, last_sync_timestamp, last_sync_method))

    conn.commit()
    conn.close()


def store_message_id(
    message_id: str,
    folder_name: str,
    filename: str
) -> None:
    """
    Queue Message-ID for storage by dedicated DB writer thread.

    Args:
        message_id: Unique email Message-ID header
        folder_name: Exchange folder name
        filename: Local .eml filename

    Note:
        Does NOT write to DB directly - puts data on queue for db_writer() thread.
        Also adds message_id to global in-flight set to prevent race conditions.
        This ensures thread-safe SQLite writes without lock contention.

    Examples:
        >>> store_message_id(
        ...     'abc123@example.com',
        ...     'Inbox',
        ...     '2025-01-15_Subject_abc123.eml'
        ... )
    """
    # Add to global set immediately (prevents duplicate downloads by other workers)
    with backed_up_message_ids_lock:
        backed_up_message_ids.add(message_id)

    # Queue for DB write
    db_queue.put((message_id, folder_name, filename))


def backup_via_ews(
    dry_run: bool = False,
    full_sync: bool = False,
    folder_filter: str | None = None
) -> bool:
    """
    Backup emails using Exchange Web Services (EWS).

    Attempts to connect to Exchange server using EWS protocol with
    auto-discovery fallback to explicit server configuration.
    Supports incremental backup by skipping existing files.

    Args:
        dry_run: If True, only test connection and list folders
        full_sync: If True, re-download all emails (ignore existing)
        folder_filter: If set, only backup this specific folder

    Returns:
        True if backup completed successfully, False if EWS connection
        failed or library not available

    Raises:
        ImportError: If exchangelib is not installed
    """
    try:
        from exchangelib import Account, Configuration, Credentials, DELEGATE
        from exchangelib.protocol import BaseProtocol, NoVerifyHTTPAdapter

        logger.info("Attempting EWS connection...")

        # SSL verification control (optional, for corporate proxies)
        # Set EWS_DISABLE_SSL_VERIFY=true in .env to disable (not recommended)
        if os.getenv('EWS_DISABLE_SSL_VERIFY', 'false').lower() == 'true':
            BaseProtocol.HTTP_ADAPTER_CLS = NoVerifyHTTPAdapter
            logger.warning("⚠️  SSL verification DISABLED (EWS_DISABLE_SSL_VERIFY=true)")

        # Setup credentials (with domain if provided)
        auth_username = f"{DOMAIN}\\{USERNAME}" if DOMAIN else USERNAME
        credentials = Credentials(username=auth_username, password=PASSWORD)

        if dry_run:
            logger.info(f"Auth Username: {auth_username}")
            logger.info(f"Email Address: {EMAIL}")
            logger.info(f"Server: {SERVER}")

        # Auto-discover or use explicit server
        try:
            account = Account(
                primary_smtp_address=EMAIL,
                credentials=credentials,
                autodiscover=True,
                access_type=DELEGATE
            )
        except Exception as e:
            logger.warning(f"Auto-discovery failed: {e}")
            logger.info(f"Trying explicit server: {SERVER}")

            config = Configuration(
                server=SERVER,
                credentials=credentials
            )
            account = Account(
                primary_smtp_address=EMAIL,
                config=config,
                autodiscover=False,
                access_type=DELEGATE
            )

        logger.info(f"EWS connected as: {account.primary_smtp_address}")

        # Get all folders (starting with standard folders)
        folders_to_backup = [
            ('Inbox', account.inbox),
            ('Sent', account.sent),
            ('Drafts', account.drafts),
            ('Deleted', account.trash),
        ]

        # Track seen folders to avoid duplicates
        seen_folders = {name for name, _ in folders_to_backup}

        # Add custom folders if available
        try:
            for folder in account.root.walk():
                folder_name = folder.name
                # Skip system folders and duplicates
                if folder_name not in SYSTEM_FOLDERS and folder_name not in seen_folders:
                    folders_to_backup.append((folder_name, folder))
                    seen_folders.add(folder_name)
        except Exception as e:
            logger.warning(f"Could not enumerate custom folders: {e}")

        # Filter by folder if specified
        if folder_filter:
            folders_to_backup = [
                (name, folder) for name, folder in folders_to_backup
                if name == folder_filter
            ]
            if not folders_to_backup:
                logger.error(f"Folder not found: {folder_filter}")
                return False

        # DRY RUN: Just list folders and email counts
        if dry_run:
            logger.info("\nDRY RUN - Available folders:\n")
            logger.info(f"{'Folder':<30} {'Email Count':<15}")
            logger.info("=" * 50)

            for folder_name, folder in folders_to_backup:
                try:
                    count = folder.total_count
                    logger.info(f"{folder_name:<30} {count:<15}")
                except Exception as e:
                    logger.info(f"{folder_name:<30} ❌ Error: {e}")

            logger.info("\nDRY RUN complete - Connection successful!")
            logger.info("Run without --dry-run to download emails")
            return True

        # Initialize metadata database for Message-ID tracking
        init_metadata_db()

        # PHASE 1: Migrate database to v4.0 schema (adds sync_state table)
        migrate_db_v3_to_v4()

        # Initialize global in-flight set with existing message IDs from DB
        with backed_up_message_ids_lock:
            backed_up_message_ids.clear()
            # Load all existing message IDs to prevent duplicate downloads
            db_path = BACKUP_PATH / '.metadata.db'
            conn = sqlite3.connect(db_path)
            cursor = conn.cursor()
            cursor.execute("SELECT message_id FROM emails")
            for row in cursor.fetchall():
                backed_up_message_ids.add(row[0])
            conn.close()
            logger.info(f"Loaded {len(backed_up_message_ids)} existing message IDs into memory")

        # Start dedicated DB writer thread (Producer/Consumer pattern)
        writer_thread = threading.Thread(target=db_writer, daemon=True, name="DBWriter")
        writer_thread.start()
        logger.debug("DB writer thread started")

        # Backup folders in parallel using ThreadPoolExecutor
        # This enables concurrent backup of multiple folders, which is
        # safe because:
        # 1. Each folder writes to separate directory
        # 2. SQLite writes are handled by dedicated db_writer thread (no lock contention)
        # 3. Python logging module is thread-safe
        total_backed_up = 0
        error_count = 0
        max_workers = min(4, len(folders_to_backup))  # Max 4 parallel folders

        logger.info(f"Starting parallel backup with {max_workers} workers")

        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            # Submit all folder backup tasks
            future_to_folder = {
                executor.submit(
                    backup_folder_ews,
                    folder,
                    folder_name,
                    full_sync
                ): folder_name
                for folder_name, folder in folders_to_backup
            }

            # Collect results as they complete
            for future in as_completed(future_to_folder):
                folder_name = future_to_folder[future]
                try:
                    backed_up = future.result()
                    total_backed_up += backed_up
                except Exception as e:
                    logger.exception(f"Error backing up {folder_name}: {e}")
                    error_count += 1

        # Shutdown DB writer thread (send sentinel + wait for full queue processing)
        queue_size = db_queue.qsize()
        if queue_size > 0:
            logger.info(f"Waiting for DB writer to process {queue_size} remaining items...")
        db_queue.put(None)
        writer_thread.join()  # No timeout - MUST wait until queue is fully empty
        logger.info("DB writer thread stopped - all items processed")

        logger.info(f"\nEWS Backup complete: {total_backed_up} emails backed up")
        if error_count > 0:
            logger.warning(f"{error_count} folder(s) failed to backup")
        return error_count == 0

    except ImportError:
        logger.warning("exchangelib not installed. Install with: pip install exchangelib")
        return False
    except Exception as e:
        logger.exception(f"EWS connection failed: {e}")
        return False


def backup_folder_ews(
    folder: Any,  # exchangelib.Folder (kept as Any due to optional dependency)
    folder_name: str,
    full_sync: bool = False
) -> int:
    """
    Backup a specific Exchange folder via EWS.

    Uses Message-ID based duplicate detection (O(1) SQLite lookup)
    instead of filesystem globbing (O(n) directory scan) for
    significantly faster incremental backups.

    Args:
        folder: Exchange folder object from exchangelib
        folder_name: Name of the folder for local storage
        full_sync: If True, re-download all emails (ignore existing)

    Returns:
        Number of emails backed up (new or updated)

    Raises:
        OSError: If cannot create folder or write files
        PermissionError: If no write permission to backup directory
    """
    # Create folder path
    folder_path = BACKUP_PATH / folder_name
    folder_path.mkdir(parents=True, exist_ok=True)

    # PHASE 0 FIX: Use global set instead of per-folder DB query
    # The global backed_up_message_ids set is already loaded at startup (line 502-506)
    # No need for per-folder SQLite queries - wastes time and duplicates data
    #
    # IMPORTANT: existing_message_ids is a REFERENCE to backed_up_message_ids, not a copy!
    # This is intentional for thread-safety - all workers share the same set via
    # backed_up_message_ids_lock to prevent duplicate downloads during parallel processing.
    # DO NOT use .copy() here or race conditions will occur!
    existing_message_ids = set() if full_sync else backed_up_message_ids

    backed_up = 0
    skipped = 0
    # Item-level errors (metadata or MIME download). If any occur, sync_state
    # must NOT advance — otherwise the failed email falls behind the
    # datetime_received filter and is never retried on incremental runs.
    item_errors = 0

    logger.info(f"\nBacking up folder: {folder_name}")

    # CRITICAL FIX: Capture backup start time for sync_state update
    # We must use the START time, not END time, to avoid missing emails
    # that arrive during the backup process
    backup_start_time = datetime.now(timezone.utc)

    try:
        # PHASE 1: Get sync state for server-side filtering
        sync_state_record = get_sync_state(folder_name)

        # CRITICAL FIX: Convert sync state timestamp to EWSDateTime once for reuse
        from exchangelib import EWSDateTime

        last_backup_ews_dt = None
        if not full_sync and sync_state_record and sync_state_record['last_sync_timestamp']:
            last_backup_ts = sync_state_record['last_sync_timestamp']

            if isinstance(last_backup_ts, str):
                dt = datetime.fromisoformat(last_backup_ts)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                last_backup_ews_dt = EWSDateTime.from_datetime(dt)
            else:
                last_backup_ews_dt = last_backup_ts

        # PHASE 0 FIX + PHASE 1: Two-stage MIME loading + Server-side filtering
        # Stage 1: Load metadata only (no mime_content yet - saves massive bandwidth)
        if last_backup_ews_dt is not None:
            # PHASE 1: Server-side filtering - only fetch items received since last backup
            logger.debug(f"Using datetime_received filter: items since {last_backup_ews_dt}")

            # CRITICAL FIX: Only use message_id for email folders (not Calendar/Contacts)
            # Check if folder supports message_id field
            try:
                items = folder.filter(
                    datetime_received__gt=last_backup_ews_dt
                ).order_by('-datetime_received').only(
                    'datetime_received',
                    'subject',
                    'message_id'
                )
            except Exception as e:
                # Fallback for non-email folders (Calendar, Contacts, etc.)
                if 'message_id' in str(e):
                    logger.debug(f"Folder {folder_name} doesn't support message_id - using fallback fields")
                    items = folder.filter(
                        datetime_received__gt=last_backup_ews_dt
                    ).order_by('-datetime_received').only(
                        'datetime_received',
                        'subject'
                    )
                else:
                    raise
        else:
            # Fallback to full scan (first sync or --full-sync)
            logger.debug("Using full folder scan (first sync or --full-sync)")

            # CRITICAL FIX: Only use message_id for email folders (not Calendar/Contacts)
            try:
                items = folder.all().order_by('-datetime_received').only(
                    'datetime_received',
                    'subject',
                    'message_id'
                )
            except Exception as e:
                # Fallback for non-email folders (Calendar, Contacts, etc.)
                if 'message_id' in str(e):
                    logger.debug(f"Folder {folder_name} doesn't support message_id - using fallback fields")
                    items = folder.all().order_by('-datetime_received').only(
                        'datetime_received',
                        'subject'
                    )
                else:
                    raise

        # PHASE 0 FIX: Increased chunk sizes for Office 365 (was 200/100)
        items.page_size = 500    # FindItem: 500 IDs per request (fewer SOAP calls)
        items.chunk_size = 250   # GetItem: 250 items per request

        # PHASE 0 FIX: Removed items.count() - triggers unnecessary EWS call
        # Using dynamic counting instead
        logger.info(f"Processing folder: {folder_name}")

        # Stage 2: Collect new items first (batch MIME loading)
        new_items_data = []  # Store metadata for new emails

        for item in items:
            try:
                # Get Message-ID for duplicate detection (with fallback)
                message_id = item.message_id or f"{item.id}-{item.datetime_received}"

                # Skip if already backed up (check both DB and in-flight set)
                # This prevents race conditions when multiple workers process same email
                if not full_sync:
                    is_duplicate = message_id in existing_message_ids
                    if not is_duplicate:
                        with backed_up_message_ids_lock:
                            is_duplicate = message_id in backed_up_message_ids

                    if is_duplicate:
                        skipped += 1
                        continue

                # PHASE 1: Early abort when reaching old emails (sorted descending)
                if not full_sync and last_backup_ews_dt is not None:
                    # CRITICAL: Early abort ONLY safe with descending sort!
                    if not hasattr(items, '_order_by') or not items._order_by:
                        logger.error("Early abort requires order_by('-datetime_received') - skipping abort!")
                    elif item.datetime_received <= last_backup_ews_dt:
                        logger.info(
                            f"Reached old emails (threshold: {last_backup_ews_dt}) "
                            f"- aborting folder scan early"
                        )
                        break

                # Collect metadata for batch MIME loading
                new_items_data.append({
                    'item': item,
                    'message_id': message_id,
                    'datetime_received': item.datetime_received,
                    'subject': item.subject or 'no_subject'
                })

            except Exception as e:
                logger.warning(f"Failed to process email metadata: {e}")
                item_errors += 1

        # Stage 3: Batch-load MIME for new items only
        # This avoids downloading full email bodies for 4,681 emails when only 1 is new
        if new_items_data:
            logger.debug(f"Batch-loading MIME for {len(new_items_data)} new emails")

            for item_data in new_items_data:
                try:
                    item = item_data['item']
                    message_id = item_data['message_id']

                    # Refresh item to load MIME content (this uses chunk_size internally)
                    # Note: refresh() doesn't accept additional_fields parameter
                    item = item.refresh()
                    mime_content = item.mime_content

                    # Convert to the report timezone. The default (Europe/Berlin)
                    # handles the common case of overnight reports that arrive
                    # after local midnight but before UTC midnight (otherwise
                    # the filename date would be off by one day).
                    timezone_name = os.getenv('REPORT_TIMEZONE', 'Europe/Berlin')
                    dt_received = item_data['datetime_received']
                    if dt_received.tzinfo is not None:
                        dt_received = dt_received.astimezone(ZoneInfo(timezone_name))
                    date_str = dt_received.strftime('%Y-%m-%d')
                    subject = sanitize_filename(
                        item_data['subject'],
                        base_path=folder_path
                    )

                    # Create filename
                    filename_base = f"{date_str}_{subject}"

                    # Handle duplicate filenames
                    filename = filename_base + '.eml'
                    counter = 1
                    while (folder_path / filename).exists():
                        filename = f"{filename_base}_{counter}.eml"
                        counter += 1

                    # Save as .eml file
                    with open(folder_path / filename, 'wb') as f:
                        f.write(mime_content)

                    # Store Message-ID in metadata database
                    store_message_id(message_id, folder_name, filename)

                    backed_up += 1

                    # Progress logging every 10 emails
                    if backed_up % 10 == 0:
                        processed = backed_up + skipped
                        logger.info(f"Progress: {processed} processed ({backed_up} new, {skipped} skipped)")

                except Exception as e:
                    logger.warning(f"Failed to backup email: {e}")
                    item_errors += 1

        # PHASE 1: Update sync state for next incremental backup
        # CRITICAL: Use backup START time, not END time, to avoid missing emails
        # CRITICAL: Only advance sync_state if ALL items succeeded. Otherwise
        # the old timestamp is kept, so the next incremental run rescans the
        # window and retries failed emails (successful ones are deduplicated
        # via Message-ID).
        if item_errors == 0:
            update_sync_state(
                folder_name,
                last_sync_timestamp=backup_start_time.isoformat(),
                last_sync_method='datetime_received' if sync_state_record else 'full_scan'
            )
        else:
            logger.warning(
                f"{folder_name}: {item_errors} item error(s) - sync_state not "
                f"advanced, failed emails will be retried on next run"
            )

        # PHASE 0: Enhanced logging for performance measurement
        processed = backed_up + skipped
        logger.info(
            f"{folder_name}: downloaded {backed_up}, skipped {skipped}, "
            f"total processed {processed}"
        )

    except Exception as e:
        logger.exception(f"Error accessing folder {folder_name}: {e}")

    return backed_up


def main() -> int:
    """
    Main entry point for EWS-only email backup script.

    Parses command-line arguments, validates environment, and initiates
    backup via EWS (Exchange Web Services).

    Returns:
        0 if successful, 1 on error, 2 on usage error, 130 on SIGINT

    Examples:
        >>> # Normal usage (not in doctest)
        >>> sys.exit(main())
    """
    parser = argparse.ArgumentParser(
        description='Backup Exchange/Office 365 emails to local filesystem'
    )
    parser.add_argument(
        '--folder',
        help='Backup specific folder only (e.g., "Inbox")',
        default=None
    )
    parser.add_argument(
        '--full-sync',
        action='store_true',
        help='Re-download all emails (default: incremental)'
    )
    parser.add_argument(
        '--dry-run',
        action='store_true',
        help='Test connection and list folders without downloading emails'
    )
    parser.add_argument(
        '--verbose',
        action='store_true',
        help='Enable verbose logging (DEBUG level)'
    )

    args = parser.parse_args()

    # Configure logging
    log_level = logging.DEBUG if args.verbose else logging.INFO
    logging.basicConfig(
        level=log_level,
        format='%(asctime)s [%(levelname)s] %(message)s',
        handlers=[
            logging.StreamHandler()
        ]
    )

    try:
        # Check dependencies
        if not check_dependencies():
            return 1

        # Validate credentials
        if not validate_credentials():
            return 1

        # Print configuration
        logger.info("=" * 60)
        logger.info("Exchange E-Mail Backup Script")
        logger.info("=" * 60)
        logger.info(f"Account: {EMAIL}")
        logger.info(f"Backup Path: {BACKUP_PATH.absolute()}")
        mode = 'DRY RUN (test only)' if args.dry_run else ('Full Sync' if args.full_sync else 'Incremental')
        logger.info(f"Mode: {mode}")
        if DOMAIN:
            logger.info(f"Domain: {DOMAIN}")
        logger.info("=" * 60)

        # Create backup directory (skip in dry-run)
        if not args.dry_run:
            BACKUP_PATH.mkdir(parents=True, exist_ok=True)

        # Use EWS for backup
        success = backup_via_ews(
            dry_run=args.dry_run,
            full_sync=args.full_sync,
            folder_filter=args.folder
        )

        if not success:
            logger.error("EWS backup failed. Check your credentials and server settings.")
            return 1

        logger.info("\n" + "=" * 60)
        logger.info("Backup completed successfully!")
        logger.info(f"Emails saved to: {BACKUP_PATH.absolute()}")
        logger.info("=" * 60)

        return 0

    except KeyboardInterrupt:
        logger.warning("\nInterrupted by user")
        return 130
    except Exception as e:
        logger.exception(f"Backup failed: {e}")
        return 1


if __name__ == '__main__':
    sys.exit(main())
