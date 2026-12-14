/* probe12.cpp —— 系统性探测 DLL 的写回能力
 *
 * 思路：如果能「打开文件 → 改字节 → 保存回同一路径」，
 *       说明 DLL 有写回能力。
 *
 * 方法：
 *   1. 复制一份源文件作为测试目标（绝不碰原文件）
 *   2. Open 该副本（GENERIC_WRITE 权限）
 *   3. 遍历 READER 对象的所有槽位，找「Save/SaveAs/Flush」
 *   4. Hook 记录所有 WriteFile，看哪个槽真的写了文件
 *   5. 检查副本文件的修改时间/大小是否变化
 */
#include <windows.h>
#include <cstdio>
#include <cstdint>

typedef HRESULT (__stdcall *pfn_CreateFactory)(void** ppOut);
typedef HRESULT (__thiscall *pfn_2)(void*, void*, void*);
typedef HRESULT (__thiscall *pfn_1)(void*, void*);
typedef HRESULT (__thiscall *pfn_3)(void*, void*, void*, void*);
typedef HRESULT (__thiscall *pfn_0)(void*);

static bool can_read(const void* p) {
    MEMORY_BASIC_INFORMATION m;
    if (!p || !VirtualQuery(p, &m, sizeof(m))) return false;
    if (m.State != MEM_COMMIT) return false;
    DWORD pr = m.Protect;
    if (pr & PAGE_NOACCESS || pr & PAGE_GUARD) return false;
    return (pr & (PAGE_READONLY|PAGE_READWRITE|PAGE_WRITECOPY|
                  PAGE_EXECUTE_READ|PAGE_EXECUTE_READWRITE|
                  PAGE_EXECUTE_WRITECOPY)) != 0;
}
static bool can_exec(const void* p) {
    MEMORY_BASIC_INFORMATION m;
    if (!p || !VirtualQuery(p, &m, sizeof(m))) return false;
    if (m.State != MEM_COMMIT) return false;
    return (m.Protect & (PAGE_EXECUTE|PAGE_EXECUTE_READ|
                         PAGE_EXECUTE_READWRITE|PAGE_EXECUTE_WRITECOPY)) != 0;
}

static uintptr_t g_base = 0;

static void file_state(const wchar_t* path, const char* label) {
    WIN32_FILE_ATTRIBUTE_DATA fad;
    if (GetFileAttributesExW(path, GetFileExInfoStandard, &fad)) {
        ULARGE_INTEGER sz;
        sz.LowPart = fad.nFileSizeLow;
        sz.HighPart = fad.nFileSizeHigh;
        printf("  %s: %llu 字节  mtime=%lu\n", label, sz.QuadPart,
               (unsigned long)fad.ftLastWriteTime.dwLowDateTime);
    } else {
        printf("  %s: 文件不存在\n", label);
    }
}

int wmain() {
    printf("=== probe12：系统性探测 DLL 写回能力 ===\n\n");

    const wchar_t* srcFile =
        L"C:\\Users\\Lenovo\\Doubao\\chats\\2026-10-10\\new-chat\\"
        L"山东联泓_HMI解析\\01_HMI提取文件\\UserTemplate\\位号面板\\MANUAL块.template";

    // 测试文件已由外部 Python 脚本准备好（C 里处理中文路径易失败）
    wchar_t testFile[MAX_PATH] =
        L"C:\\Users\\Lenovo\\AppData\\Local\\Temp\\sdff_write_test\\copy.template";
    printf("测试文件: %ls\n", testFile);
    file_state(testFile, "初始");

    // 装 Hook
    HMODULE hHook = LoadLibraryW(L"hook_iat.dll");
    auto install = hHook ? (int (*)(uintptr_t))GetProcAddress(hHook, "hook_install") : nullptr;
    auto uninst = hHook ? (void (*)())GetProcAddress(hHook, "hook_uninstall") : nullptr;

    fflush(stdout);
    SetDllDirectoryW(L"C:\\Users\\Lenovo\\Desktop\\SDFF2XML工具");
    HMODULE h = LoadLibraryW(L"SDFFD.dll");
    if (!h) return 1;
    g_base = (uintptr_t)h;
    if (install) install(g_base);

    void* factory = nullptr;
    ((pfn_CreateFactory)GetProcAddress(h, "CreateSDFFFactory"))(&factory);
    if (!factory) return 1;
    void** fvt = *(void***)factory;

    // 打开副本
    printf("\n--- 打开副本 vt[4](copy, &reader) ---\n");
    void* reader = nullptr;
    fflush(stdout);
    HRESULT hr = ((pfn_2)fvt[4])(factory, (void*)testFile, &reader);
    printf("  hr=0x%08lX reader=%p\n", (unsigned long)hr, reader);
    fflush(stdout);
    if (FAILED(hr) || !reader) return 1;

    void** rvt = *(void***)reader;

    // 遍历所有槽位，每调一个都检查文件是否变化
    printf("\n--- 遍历所有槽位，检查文件是否被写 ---\n");
    for (int i = 3; i < 20; i++) {
        void* fn = rvt[i];
        if (!fn || !can_exec(fn)) continue;

        printf("\n[槽 %2d] RVA 0x%05X\n", i, (unsigned)((uintptr_t)fn - g_base));

        // 依次试 0/1/2 参
        printf("  0参: ");
        fflush(stdout);
        HRESULT r = ((pfn_0)fn)(reader);
        printf("hr=0x%08lX  ", (unsigned long)r);
        fflush(stdout);
        file_state(testFile, "文件");

        printf("  1参(dummy buf): ");
        fflush(stdout);
        char dummy[256] = {0};
        r = ((pfn_1)fn)(reader, dummy);
        printf("hr=0x%08lX  ", (unsigned long)r);
        fflush(stdout);
        file_state(testFile, "文件");

        printf("  2参(buf, len): ");
        fflush(stdout);
        r = ((pfn_2)fn)(reader, dummy, (void*)256);
        printf("hr=0x%08lX  ", (unsigned long)r);
        fflush(stdout);
        file_state(testFile, "文件");
    }

    if (uninst) uninst();
    printf("\n--- hook 日志 ---\n");
    FILE* f = fopen("hook_iat.log", "r");
    if (f) {
        char line[512];
        int n = 0;
        while (fgets(line, sizeof(line), f) && n < 40) {
            printf("%s", line);
            n++;
        }
        fclose(f);
    }

    printf("\n=== 完成 ===\n");
    return 0;
}
