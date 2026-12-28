// The main handler and each job have their own connection. All values are bound.
#include <sqlite3.h>
#include <pthread.h>
#include <string.h>
#include <sys/stat.h>
#include <limits.h>

static sqlite3 *db;
static pthread_mutex_t db_lock = PTHREAD_MUTEX_INITIALIZER;

static char database[PATH_MAX];

// The main HTTP reactor owns this connection. Job workers have separate processes.
static int connect_db(int create) {
    if (db) return 0;
    if (!database[0]) return -1;
    sqlite3 *conn = NULL;
    int flags = SQLITE_OPEN_READWRITE | SQLITE_OPEN_NOFOLLOW;
    if (create) flags |= SQLITE_OPEN_CREATE;
    int rc = sqlite3_open_v2(database, &conn, flags, NULL);
    if (rc != SQLITE_OK ||
        sqlite3_busy_timeout(conn, 1500) != SQLITE_OK ||
        sqlite3_exec(conn, "PRAGMA trusted_schema=OFF; PRAGMA cache_size=-128;"
                           "PRAGMA synchronous=FULL;", NULL, NULL, NULL) != SQLITE_OK ||
        (create && sqlite3_exec(conn, "CREATE TABLE IF NOT EXISTS state("
            "key TEXT PRIMARY KEY,value TEXT NOT NULL) WITHOUT ROWID;",
            NULL, NULL, NULL) != SQLITE_OK)) {
        sqlite3_close(conn);
        return -1;
    }
    db = conn;
    return 0;
}

int panel_open(const char *path, size_t n) {
    if (!n || n >= sizeof database || database[0] || memchr(path, 0, n)) return -1;
    memcpy(database, path, n);
    database[n] = 0;
    mode_t old = umask(0077);
    int rc = connect_db(1);
    umask(old);
    return rc;
}

void panel_store_idle(void) {
    pthread_mutex_lock(&db_lock);
    if (db && sqlite3_close(db) == SQLITE_OK) db = NULL;
    pthread_mutex_unlock(&db_lock);
}

static int read_key(const char *key, size_t n, char *dest, size_t cap) {
    sqlite3_stmt *stmt = NULL;
    if (connect_db(0) || sqlite3_prepare_v2(db,"SELECT value FROM state WHERE key=?1",-1,&stmt,NULL)) return -1;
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

static int write_key(const char *key, size_t n, const char *value, size_t bytes) {
    sqlite3_stmt *stmt = NULL;
    if (connect_db(0) || bytes > 8192 || sqlite3_prepare_v2(db,
        "INSERT OR REPLACE INTO state(key,value) VALUES(?1,?2)",-1,&stmt,NULL)) return -1;
    int ok = sqlite3_bind_text(stmt,1,key,n,SQLITE_TRANSIENT) == SQLITE_OK &&
             sqlite3_bind_text(stmt,2,bytes ? value : "",bytes,SQLITE_TRANSIENT) == SQLITE_OK &&
             sqlite3_step(stmt) == SQLITE_DONE;
    sqlite3_finalize(stmt);
    return ok ? 0 : -1;
}

int panel_read(const char *key, size_t n, char *dest, size_t cap) {
    pthread_mutex_lock(&db_lock);
    int rc = read_key(key, n, dest, cap);
    pthread_mutex_unlock(&db_lock);
    return rc;
}

int panel_write(const char *key, size_t n, const char *value, size_t bytes) {
    pthread_mutex_lock(&db_lock);
    int rc = write_key(key, n, value, bytes);
    pthread_mutex_unlock(&db_lock);
    return rc;
}
