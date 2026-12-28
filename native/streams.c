// Linux bridge for sockets detached by Blood after a validated HTTP upgrade.
// One bounded, short-lived thread per visible stream, no listener or idle worker.
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <poll.h>
#include <pthread.h>
#include <pty.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/prctl.h>
#include <sys/socket.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

enum { LIMIT=12, MAX_FRAME=16384 };
struct stream {
    uint64_t id;
    int fd;
    time_t expires;
    char source[PATH_MAX+80];
};
static struct stream slots[LIMIT];
static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER;
static uint64_t sequence;

static time_t now(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC,&ts);
    return ts.tv_sec;
}

extern void panel_activity(void);

int panel_streaming(void) {
    pthread_mutex_lock(&lock);
    int busy=0;
    for (int i=0;i<LIMIT;i++) {
        if (slots[i].id && (slots[i].fd>=0 || now()<slots[i].expires)) {
            busy=1;
            break;
        }
    }
    pthread_mutex_unlock(&lock);
    return busy;
}

uint64_t panel_stage(const char *source, size_t n, uint64_t seconds) {
    if (n < 3 || n >= sizeof slots[0].source || !seconds || memchr(source,0,n)) return 0;
    pthread_mutex_lock(&lock);
    uint64_t id=0;
    for (int i=0;i<LIMIT;i++) {
        struct stream *s=&slots[i];
        if (s->id && (s->fd >= 0 || now()<s->expires)) continue;
        memcpy(s->source,source,n);
        s->source[n]=0;
        s->fd=-1;
        s->expires=now()+5;
        s->id=id=(++sequence<<16) | (seconds>900?900:seconds);
        break;
    }
    pthread_mutex_unlock(&lock);
    return id;
}

void panel_revoke(void) {
    pthread_mutex_lock(&lock);
    for(int i=0;i<LIMIT;i++) {
        if (!slots[i].id) continue;
        if(slots[i].fd>=0) shutdown(slots[i].fd,SHUT_RDWR);
        else slots[i].id=0;
    }
    pthread_mutex_unlock(&lock);
}

static int send_all(int fd,const void *ptr,size_t n) {
    const unsigned char *p=ptr;
    while(n) {
        ssize_t r=send(fd,p,n,MSG_NOSIGNAL);
        if(r<0 && errno==EINTR) continue;
        if(r<0 && (errno==EAGAIN || errno==EWOULDBLOCK)) {
            struct pollfd out={fd,POLLOUT,0};
            if(poll(&out,1,1500)>0 && (out.revents&POLLOUT)) continue;
        }
        if(r<=0) return -1;
        p+=r; n-=r;
    }
    return 0;
}

static int frame(int fd,int op,const void *p,size_t n) {
    unsigned char head[]={128|op,n<126?n:126,n>>8,n};
    if(send_all(fd,head,n<126?2:4)) return -1;
    return send_all(fd,p,n);
}

// Browsers send binary keyboard data and a separate five-byte resize packet.
// Refuse extensions, fragmented frames, unmasked clients and unbounded payloads.
static int receive(int fd,int master,unsigned char *in,size_t *used) {
    ssize_t got=recv(fd,in+*used,MAX_FRAME+8-*used,0);
    if(got<=0) return -1;
    *used+=got;
    while(*used>=2) {
        size_t n=in[1]&127, at=2;
        int op=in[0]&15;
        if((in[0]&240)!=128 || !(in[1]&128) || n==127 || (op>=8 && n>125)) return -1;
        if(n==126) {
            if(*used<4) break;
            n=in[2]*256+in[3]; at=4;
            if(n<126 || n>MAX_FRAME) return -1;
        }
        if(*used<at+4+n) break;
        unsigned char *p=in+at+4;
        for(size_t i=0;i<n;i++) p[i]^=in[at+i%4];
        if(op==8) return -1;
        if(op==9) {
            if(frame(fd,10,p,n)) return -1;
        } else if(op==2 && master>=0 && n) {
            if(p[0]==1 && n==5) {
                struct winsize ws={.ws_col=p[1]*256+p[2],.ws_row=p[3]*256+p[4]};
                if(ws.ws_col>=10 && ws.ws_col<=500 && ws.ws_row>=3 && ws.ws_row<=200)
                    ioctl(master,TIOCSWINSZ,&ws);
            } else if(p[0]==0) {
                for(size_t i=1;i<n;) {
                    ssize_t r=write(master,p+i,n-i);
                    if(r<=0) return -1;
                    i+=r;
                }
            } else return -1;
        } else if(op!=10) return -1;
        *used-=at+4+n;
        memmove(in,in+at+4+n,*used);
    }
    return 0;
}

static int source_fd(struct stream *s,pid_t *child) {
    char *arg=s->source+2;
    int terminal=s->source[0]=='t',fds[2]={-1,-1};
    struct winsize ws={.ws_row=28,.ws_col=100};
    if(!terminal && pipe2(fds,O_CLOEXEC)) return -1;
    pid_t parent=getpid();
    *child=terminal?forkpty(&fds[0],NULL,NULL,&ws):fork();
    if(!*child) {
        if(prctl(PR_SET_PDEATHSIG,SIGKILL,0,0,0) || getppid()!=parent) _exit(126);
        sigset_t empty;
        sigemptyset(&empty);
        sigprocmask(SIG_SETMASK,&empty,NULL);
        if(!terminal) {
            dup2(fds[1],1);
            int dev=open("/dev/null",O_RDWR);
            if(dev<0) _exit(126);
            dup2(dev,0);dup2(dev,2);
        }
        if(terminal) {
            execlp("env","env","TERM=xterm-256color","tmux","-S",arg,"attach-session","-t","panel",(char*)NULL);
        } else if(s->source[0]=='j') {
            execlp("journalctl","journalctl","--no-pager","-o","short-iso","-n","100","-f","-u",arg,(char*)NULL);
        } else {
            execlp("tail","tail","-n","100","-F",s->source[0]=='s'?"/var/log/messages":arg,(char*)NULL);
        }
        _exit(127);
    }
    if(!terminal) close(fds[1]);
    if(*child<0) { if(!terminal) close(fds[0]); return -1; }
    fcntl(fds[0],F_SETFD,FD_CLOEXEC);
    fcntl(fds[0],F_SETFL,O_NONBLOCK);
    return fds[0];
}

static void *stream_main(void *arg) {
    struct stream *s=arg;
    int fd=s->fd;
    pid_t pid=-1;
    int src=source_fd(s,&pid);
    unsigned char in[MAX_FRAME+8],buf[8192];
    char line[8192],plain[80],tag[80];
    size_t used=0,len=0;
    int discard=0;
    if(s->source[0]=='s') {
        snprintf(plain,sizeof plain," %.64s: ",s->source+2);
        snprintf(tag,sizeof tag," %.64s[",s->source+2);
    }
    while(src>=0 && now()<s->expires) {
        struct pollfd fds[2]={{fd,POLLIN,0},{src,POLLIN,0}};
        int rc=poll(fds,2,1000);
        if(rc<0 && errno==EINTR) continue;
        if(rc<0) break;
        if(fds[0].revents && receive(fd,s->source[0]=='t'?src:-1,in,&used)) break;
        if(!fds[1].revents) continue;
        ssize_t n=read(src,buf,sizeof buf);
        if(n<=0) break;
        if(s->source[0]!='s') {
            if(frame(fd,2,buf,n)) break;
        } else {
            for(ssize_t i=0;i<n;i++) {
                if(len<sizeof line-1) line[len++]=buf[i]; else discard=1;
                if(buf[i]!='\n') continue;
                line[len]=0;
                if(!discard && (strstr(line,plain)||strstr(line,tag)) && frame(fd,2,line,len)) goto done;
                len=0;discard=0;
            }
        }
    }
done:
    if(src>=0) close(src);
    if(pid>0) {
        kill(pid,SIGKILL);
        while(waitpid(pid,NULL,0)<0 && errno==EINTR) {}
    }
    frame(fd,8,NULL,0);
    pthread_mutex_lock(&lock);
    close(fd);
    s->id=0;
    pthread_mutex_unlock(&lock);
    panel_activity();
    return NULL;
}

void panel_attach(uint64_t id,int fd) {
    pthread_mutex_lock(&lock);
    for(int i=0;i<LIMIT;i++) {
        struct stream *s=&slots[i];
        if(!id || s->id!=id || s->fd>=0 || s->expires<=now()) continue;
        s->fd=fcntl(fd,F_DUPFD_CLOEXEC,3);
        s->expires=now()+(id&65535);
        pthread_t tid;
        if(s->fd>=0 && !pthread_create(&tid,NULL,stream_main,s)) pthread_detach(tid);
        else { if(s->fd>=0) close(s->fd); s->id=0; }
        break;
    }
    pthread_mutex_unlock(&lock);
}
