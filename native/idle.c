#define _GNU_SOURCE
#include <link.h>
#include <stddef.h>
#include <pthread.h>
#include <errno.h>
#include <time.h>
#include <sys/auxv.h>
#include <sys/mman.h>

extern int panel_streaming(void);
extern void panel_store_idle(void);

// Limit reclamation to whole, immutable file pages in the main executable.
// Linux can fault them back from its page cache. Never touch .data, BSS,
// writable segments made read-only by RELRO, stacks or anonymous memory.
static int release_image(struct dl_phdr_info *info, size_t size, void *arg) {
    (void)size;
    (void)arg;
    if ((uintptr_t)info->dlpi_phdr != getauxval(AT_PHDR)) return 0;
    uintptr_t page = getauxval(AT_PAGESZ);
    if (!page) return 1;
    for (int i = 0; i < info->dlpi_phnum; ++i) {
        const ElfW(Phdr) *ph = &info->dlpi_phdr[i];
        if (ph->p_type != PT_LOAD || (ph->p_flags & PF_W)) continue;
        uintptr_t base = info->dlpi_addr + ph->p_vaddr;
        uintptr_t start = (base + page - 1) & ~(page - 1);
        uintptr_t end = (base + ph->p_filesz) & ~(page - 1);
        if (end > start) {
            madvise((void *)start, end - start, MADV_DONTNEED);
        }
    }
    return 1;
}

// One sleeper per burst. Once it exits the server blocks on network I/O
// without ticking, sampling sensors or keeping a cleanup thread alive.
static pthread_mutex_t guard = PTHREAD_MUTEX_INITIALIZER;
static struct timespec deadline;
static int armed;

static void *release_when_idle(void *unused) {
    (void)unused;
    pthread_mutex_lock(&guard);
    for (;;) {
        struct timespec target = deadline;
        pthread_mutex_unlock(&guard);
        int rc;
        do {
            rc = clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &target, NULL);
        } while (rc == EINTR);
        pthread_mutex_lock(&guard);
        if (rc) break;
        if (target.tv_sec != deadline.tv_sec || target.tv_nsec != deadline.tv_nsec) continue;
        if (!panel_streaming()) {
            panel_store_idle();
            dl_iterate_phdr(release_image, NULL);
        }
        break;
    }
    armed = 0;
    pthread_mutex_unlock(&guard);
    return NULL;
}

void panel_activity(void) {
    pthread_mutex_lock(&guard);
    clock_gettime(CLOCK_MONOTONIC, &deadline);
    deadline.tv_sec += 5;
    if (!armed) {
        pthread_t tid;
        if (pthread_create(&tid, NULL, release_when_idle, NULL) == 0) {
            armed = 1;
            pthread_detach(tid);
        }
    }
    pthread_mutex_unlock(&guard);
}
