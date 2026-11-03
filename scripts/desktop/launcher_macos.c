/* Rubban.app's executable (015): runs the bundled Python inside this process, so macOS knows the
 * app as Rubban (menu bar, Background Activity, crash reports) rather than as "python3".
 *
 * Equivalent to: RUBBAN_APP_LAUNCHER=<app> Resources/python/bin/python3 -P -m rubban.desktop ARGS.
 * sys.executable stays the bundled python3, so the server and every other self-launch run it.
 * Isolated: no PYTHON* variables and no user site-packages reach the app; it runs what it ships.
 * A failure says why on stderr (Console.app shows it) and exits 70 (EX_SOFTWARE). */

#include <Python.h>
#include <libgen.h>
#include <limits.h>
#include <mach-o/dyld.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int resolve(char *out, const char *dir, const char *rel) {
    char joined[PATH_MAX];
    if (snprintf(joined, sizeof joined, "%s/%s", dir, rel) >= (int)sizeof joined) return 0;
    return realpath(joined, out) != NULL;
}

static int fail(const char *what) {
    fprintf(stderr, "Rubban: %s\n", what);
    return 70;
}

static int set(PyConfig *config, wchar_t **field, const char *value) {
    return !PyStatus_Exception(PyConfig_SetBytesString(config, field, value));
}

int main(int argc, char **argv) {
    char exe[PATH_MAX], real[PATH_MAX], macos[PATH_MAX];
    char app[PATH_MAX], home[PATH_MAX], python[PATH_MAX];
    uint32_t size = sizeof exe;
    if (_NSGetExecutablePath(exe, &size) != 0 || realpath(exe, real) == NULL)
        return fail("cannot find its own executable");
    strlcpy(macos, dirname(real), sizeof macos); /* Contents/MacOS */
    if (!resolve(app, macos, "../..") || !resolve(home, macos, "../Resources/python") ||
        !resolve(python, home, "bin/python3"))
        return fail("the bundled Python is missing from the app (Contents/Resources/python)");
    setenv("RUBBAN_APP_LAUNCHER", app, 1);
    /* The servers and tools the app starts run python3 -P: they inherit this, so they never
     * read the user's own site-packages either. */
    setenv("PYTHONNOUSERSITE", "1", 1);

    PyPreConfig pre;
    PyPreConfig_InitIsolatedConfig(&pre);
    pre.configure_locale = 1; /* as the python3 binary does: the user's locale for text */
    PyStatus status = Py_PreInitialize(&pre);
    if (PyStatus_Exception(status)) Py_ExitStatusException(status);

    PyConfig config;
    PyConfig_InitIsolatedConfig(&config); /* -I: implies -P, -E and -s */
    config.parse_argv = 0;                /* ARGS are the app's, not Python's */
    config.write_bytecode = 0;            /* the signed app is never written to */
    config.install_signal_handlers = 1;   /* SIGINT and SIGTERM behave as in python3 */
    status = PyConfig_SetBytesArgv(&config, argc, argv);
    if (PyStatus_Exception(status) || !set(&config, &config.home, home) ||
        !set(&config, &config.executable, python) ||
        !set(&config, &config.run_module, "rubban.desktop")) {
        PyConfig_Clear(&config);
        return fail("cannot configure the bundled Python");
    }
    status = Py_InitializeFromConfig(&config);
    PyConfig_Clear(&config);
    if (PyStatus_Exception(status)) Py_ExitStatusException(status);
    return Py_RunMain();
}
