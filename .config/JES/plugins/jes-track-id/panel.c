#define _GNU_SOURCE
#include "jes-native-panel.h"
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdio.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/prctl.h>
#include <sys/wait.h>
#include <unistd.h>

static int companion_path(char *path, size_t cap) {
    // The source host is launched as: jes-plugin-host --source DIRECTORY panel.c.
    FILE *f = fopen("/proc/self/cmdline", "re");
    if (!f) return 0;
    char argv[8192];
    size_t n = fread(argv, 1, sizeof argv, f);
    int ok = !ferror(f);
    fclose(f);
    if (!ok || !n || n == sizeof argv || argv[n-1] != '\0') return 0;
    size_t pos = strlen(argv) + 1;
    if (pos >= n || strcmp(argv + pos, "--source")) return 0;
    pos += sizeof "--source";
    if (pos >= n || argv[pos] != '/') return 0;
    const char *root = argv + pos;
    pos += strlen(root) + 1;
    if (pos >= n || strcmp(argv + pos, "panel.c")) return 0;
    int len = snprintf(path, cap, "%s/jes-track-id", root);
    return len > 0 && (size_t)len < cap;
}

ptrdiff_t jes_isolated_panel_v1(const char *request_json, char *response, size_t cap) {
    static const char error[] = "{\"rows\":[{\"text\":\"Track ID: helper failed. Check Python 3 and the plugin installation.\"}]}";
    char helper[8192];
    int req = -1, channel[2];
    if (!companion_path(helper, sizeof helper)) goto failed;
    req = memfd_create("track-id-request", MFD_CLOEXEC);
    if (req < 0) goto failed;
    const char *p = request_json;
    for (size_t left = strlen(p); left;) {
        ssize_t n = write(req, p, left);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) goto failed;
        p += n;
        left -= (size_t)n;
    }
    if (lseek(req, 0, SEEK_SET) < 0 || pipe2(channel, O_CLOEXEC) < 0) goto failed;
    pid_t parent = getpid();
    pid_t pid = fork();
    if (pid == 0) {
        if (prctl(PR_SET_PDEATHSIG, SIGKILL) || getppid() != parent ||
            dup2(req, STDIN_FILENO) < 0 || dup2(channel[1], STDOUT_FILENO) < 0) _exit(126);
        execl(helper, helper, "panel", (char *)0);
        _exit(127);
    }
    close(req);
    req = -1;
    close(channel[1]);
    if (pid < 0) {
        close(channel[0]);
        goto failed;
    }
    size_t len = 0;
    int valid = 1;
    while (len < cap) {
        ssize_t n = read(channel[0], response + len, cap - len);
        if (n < 0 && errno == EINTR) continue;
        if (n < 0) valid = 0;
        if (n <= 0) break;
        len += (size_t)n;
    }
    close(channel[0]);
    if (!valid || len == cap) kill(pid, SIGKILL);
    int status;
    pid_t waited;
    do { waited = waitpid(pid, &status, 0); } while (waited < 0 && errno == EINTR);
    if (valid && len > 0 && len < cap && waited == pid && WIFEXITED(status) && WEXITSTATUS(status) == 0)
        return (ptrdiff_t)len;
failed:
    if (req >= 0) close(req);
    if (cap < sizeof error - 1) return -1;
    memcpy(response, error, sizeof error - 1);
    return sizeof error - 1;
}
