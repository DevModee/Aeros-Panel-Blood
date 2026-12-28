// The main handler and each job have their own connection. All values are bound.
#include <sqlite3.h>
#include <string.h>
#include <sys/stat.h>
#include <limits.h>

static sqlite3 *db;

int panel_open(const char *path, size_t n) {
    char file[PATH_MAX];
    if (!n || n >= sizeof file || db) return -1;
    memcpy(file, path, n);
    file[n] = 0;
    mode_t old = umask(0077);
    int result = sqlite3_open_v2(file, &db, SQLITE_OPEN_READWRITE | SQLITE_OPEN_CREATE |
                                 SQLITE_OPEN_NOFOLLOW, NULL);
    umask(old);
    if (result != SQLITE_OK) return -1;
    sqlite3_busy_timeout(db, 1500);
    return sqlite3_exec(db,
        "PRAGMA trusted_schema=OFF; PRAGMA cache_size=-128; PRAGMA synchronous=FULL;"
        "CREATE TABLE IF NOT EXISTS state(key TEXT PRIMARY KEY,value TEXT NOT NULL) WITHOUT ROWID;",
        NULL, NULL, NULL) == SQLITE_OK ? 0 : -1;
}

int panel_read(const char *key, size_t n, char *dest, size_t cap) {
    sqlite3_stmt *stmt = NULL;
    if (!db || sqlite3_prepare_v2(db,"SELECT value FROM state WHERE key=?1",-1,&stmt,NULL)) return -1;
    int len = -1;
    if (sqlite3_bind_text(stmt,1,key,n,SQLITE_TRANSIENT) == SQLITE_OK) {
        int rc = sqlite3_step(stmt);
        if (rc == SQLITE_DONE) len = -2;
        if (rc == SQLITE_ROW) {
            const unsigned char *v = sqlite3_column_text(stmt,0);
            int bytes = sqlite3_column_bytes(stmt,0);
            if (v && bytes >= 0 && (size_t)bytes <= cap) {
                memcpy(dest,v,bytes);
                len = bytes;
            }
        }
    }
    sqlite3_finalize(stmt);
    return len;
}

int panel_write(const char *key, size_t n, const char *value, size_t bytes) {
    sqlite3_stmt *stmt = NULL;
    if (!db || bytes > 8192 || sqlite3_prepare_v2(db,
        "INSERT OR REPLACE INTO state(key,value) VALUES(?1,?2)",-1,&stmt,NULL)) return -1;
    int ok = sqlite3_bind_text(stmt,1,key,n,SQLITE_TRANSIENT) == SQLITE_OK &&
             sqlite3_bind_text(stmt,2,bytes ? value : "",bytes,SQLITE_TRANSIENT) == SQLITE_OK &&
             sqlite3_step(stmt) == SQLITE_DONE;
    sqlite3_finalize(stmt);
    return ok ? 0 : -1;
}
