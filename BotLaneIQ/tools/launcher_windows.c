/* BotLane IQ portable launcher.
 * Invokes the bundled Python directly, never a command shell or system Python.
 * Build: zig cc -target x86_64-windows-gnu -municode -mwindows -O2
 *        tools/launcher_windows.c -o BotLaneIQ.exe -luser32
 */
#ifndef UNICODE
#define UNICODE
#endif
#ifndef _UNICODE
#define _UNICODE
#endif
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <wchar.h>
#include <stdlib.h>

#define PATH_CAP 32768

static int append(wchar_t *target, const wchar_t *tail, size_t capacity) {
    size_t a = wcslen(target), b = wcslen(tail);
    if (a+b+1 > capacity) return 0;
    memcpy(target+a, tail, (b+1)*sizeof(wchar_t));
    return 1;
}

static void failure(const wchar_t *text, DWORD error) {
    wchar_t explanation[1024] = {0};
    wchar_t *system = NULL;
    FormatMessageW(FORMAT_MESSAGE_ALLOCATE_BUFFER|FORMAT_MESSAGE_FROM_SYSTEM|
                   FORMAT_MESSAGE_IGNORE_INSERTS, NULL, error, 0,
                   (LPWSTR)&system, 0, NULL);
    wcsncpy(explanation, text, 700);
    explanation[700] = L'\0';
    if (system) {
        append(explanation, L"\n\n", 1024);
        append(explanation, system, 1024);
        LocalFree(system);
    }
    MessageBoxW(NULL, explanation, L"BotLane IQ", MB_OK|MB_ICONERROR);
}

int WINAPI wWinMain(HINSTANCE instance, HINSTANCE previous, PWSTR args, int show) {
    (void)instance; (void)previous; (void)args; (void)show;
    wchar_t *directory = HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY,
                                  PATH_CAP*sizeof(wchar_t));
    wchar_t *python = HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY,
                               PATH_CAP*sizeof(wchar_t));
    wchar_t *script = HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY,
                               PATH_CAP*sizeof(wchar_t));
    wchar_t *command = HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY,
                                PATH_CAP*sizeof(wchar_t));
    if (!directory || !python || !script || !command) {
        failure(L"Memoria insufficiente per avviare l'applicazione.", ERROR_NOT_ENOUGH_MEMORY);
        return 1;
    }
    DWORD n = GetModuleFileNameW(NULL, directory, PATH_CAP);
    if (!n || n >= PATH_CAP-1) {
        failure(L"Impossibile determinare la cartella dell'applicazione.", GetLastError());
        return 1;
    }
    wchar_t *last = wcsrchr(directory, L'\\');
    if (!last) { failure(L"Percorso dell'applicazione non valido.", ERROR_BAD_PATHNAME); return 1; }
    *last = L'\0';
    if (!append(python, directory, PATH_CAP) ||
        !append(python, L"\\runtime\\pythonw.exe", PATH_CAP) ||
        !append(script, directory, PATH_CAP) ||
        !append(script, L"\\desktop.py", PATH_CAP)) {
        failure(L"Percorso troppo lungo.", ERROR_FILENAME_EXCED_RANGE);
        return 1;
    }
    if (GetFileAttributesW(python) == INVALID_FILE_ATTRIBUTES ||
        GetFileAttributesW(script) == INVALID_FILE_ATTRIBUTES) {
        failure(L"File dell'applicazione mancanti. Estrai l'intera cartella dallo ZIP prima di aprire BotLaneIQ.exe.",
                ERROR_FILE_NOT_FOUND);
        return 1;
    }
    /* Windows filenames cannot contain a quote; each path is quoted in full.
       Both end in a filename, so there is no trailing backslash to escape. */
    if (!append(command, L"\"", PATH_CAP) || !append(command, python, PATH_CAP) ||
        !append(command, L"\" -I -B \"", PATH_CAP) ||
        !append(command, script, PATH_CAP) || !append(command, L"\"", PATH_CAP)) {
        failure(L"Percorso troppo lungo.", ERROR_FILENAME_EXCED_RANGE);
        return 1;
    }
    wchar_t logfile[PATH_CAP] = {0};
    DWORD ln = GetEnvironmentVariableW(L"LOCALAPPDATA", logfile, PATH_CAP);
    if (!ln || ln >= PATH_CAP) {
        logfile[0] = L'\0';
        GetTempPathW(PATH_CAP, logfile);
    }
    if (wcslen(logfile) && logfile[wcslen(logfile)-1] == L'\\')
        logfile[wcslen(logfile)-1] = L'\0';
    HANDLE log = INVALID_HANDLE_VALUE, input = INVALID_HANDLE_VALUE;
    SECURITY_ATTRIBUTES security = {sizeof(SECURITY_ATTRIBUTES), NULL, TRUE};
    if (append(logfile, L"\\BotLaneIQ", PATH_CAP)) {
        CreateDirectoryW(logfile, NULL);
        if (append(logfile, L"\\startup.log", PATH_CAP)) {
            log = CreateFileW(logfile, FILE_APPEND_DATA, FILE_SHARE_READ|FILE_SHARE_WRITE,
                              &security, OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
        }
    }
    STARTUPINFOW start;
    PROCESS_INFORMATION process;
    ZeroMemory(&start, sizeof(start)); start.cb = sizeof(start);
    ZeroMemory(&process, sizeof(process));
    BOOL inherit = FALSE;
    if (log != INVALID_HANDLE_VALUE) {
        input = CreateFileW(L"NUL", GENERIC_READ, FILE_SHARE_READ|FILE_SHARE_WRITE,
                            &security, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
        if (input != INVALID_HANDLE_VALUE) {
            start.dwFlags |= STARTF_USESTDHANDLES;
            start.hStdOutput = log; start.hStdError = log; start.hStdInput = input;
            inherit = TRUE;
        }
    }
    BOOL ok = CreateProcessW(python, command, NULL, NULL, inherit,
                            CREATE_UNICODE_ENVIRONMENT|CREATE_NO_WINDOW,
                            NULL, directory, &start, &process);
    DWORD error = GetLastError();
    if (input != INVALID_HANDLE_VALUE) CloseHandle(input);
    if (log != INVALID_HANDLE_VALUE) CloseHandle(log);
    if (!ok) {
        failure(L"Avvio del runtime non riuscito.", error);
        return 1;
    }
    CloseHandle(process.hThread);
    WaitForSingleObject(process.hProcess, INFINITE);
    DWORD exitcode = 1;
    GetExitCodeProcess(process.hProcess, &exitcode);
    CloseHandle(process.hProcess);
    HeapFree(GetProcessHeap(), 0, command);
    HeapFree(GetProcessHeap(), 0, script);
    HeapFree(GetProcessHeap(), 0, python);
    HeapFree(GetProcessHeap(), 0, directory);
    if (exitcode != 0) {
        MessageBoxW(NULL,
            L"L'applicazione si è chiusa con un errore.\n"
            L"I dettagli sono in %LOCALAPPDATA%\\BotLaneIQ\\startup.log.\n"
            L"Puoi anche usare AVVIA_DIAGNOSTICA.cmd nella cartella estratta.",
            L"BotLane IQ", MB_OK|MB_ICONERROR);
    }
    return (int)exitcode;
}

