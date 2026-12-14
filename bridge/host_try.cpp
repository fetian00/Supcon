/* host_hook.cpp —— 32 位宿主：加载 SDFFD.dll + 安装 Hook，再运行动作
 *
 * 用途：作为「靶进程」，让官方 SDFF2XMLD.exe 的逻辑在 Hook 下运行，
 *       记录它对 DLL 接口的所有调用。
 *
 * 更简单的思路：直接 Hook SDFFD.dll 的导出函数 + vtable 调用，
 * 记录「XML→SDFF 写回」时到底走了哪些路径。
 *
 * 但官方 exe 会挂起，无法稳定运行。
 *
 * 因此改用**直接验证法**：
 *   既然 vt[4](path, &reader) 能打开文件（GENERIC_WRITE），
 *   那 reader 内部持有文件句柄。
 *   如果存在「Save/Flush」方法，调用后文件应变化。
 *   但盲试崩溃 → 改用逐槽「安全调用」：先只调 0 参，且用 SEH 保护。
 *
 * MinGW 无 SEH，改用 SetUnhandledExceptionFilter + 子进程隔离：
 *   每个槽位单独起一个进程试，崩溃不影响其它。
 */
#include <windows.h>
#include <cstdio>
#include <cstdint>
#include <cstdlib>

typedef HRESULT (__stdcall *pfn_CreateFactory)(void** ppOut);
typedef HRESULT (__thiscall *pfn_2)(void*, void*, void*);
typedef HRESULT (__thiscall *pfn_0)(void*);
typedef HRESULT (__thiscall *pfn_1)(void*, void*);
typedef HRESULT (__thiscall *pfn_3)(void*, void*, void*, void*);

static uintptr_t g_base = 0;

// 全局：当前测试的槽位号（崩溃时可从另一个进程读到进度）
int main(int argc, char** argv) {
    int slot = (argc > 1) ? atoi(argv[1]) : -1;

    const wchar_t* testFile =
        L"C:\\Users\\Lenovo\\AppData\\Local\\Temp\\sdff_write_test\\copy.template";

    SetDllDirectoryW(L"C:\\Users\\Lenovo\\Desktop\\SDFF2XML工具");
    HMODULE h = LoadLibraryW(L"SDFFD.dll");
    if (!h) return 1;
    g_base = (uintptr_t)h;

    void* factory = nullptr;
    ((pfn_CreateFactory)GetProcAddress(h, "CreateSDFFFactory"))(&factory);
    if (!factory) return 1;
    void** fvt = *(void***)factory;

    void* reader = nullptr;
    HRESULT hr = ((pfn_2)fvt[4])(factory, (void*)testFile, &reader);
    if (FAILED(hr) || !reader) return 1;

    if (slot < 0) {
        // 列出所有槽位
        void** rvt = *(void***)reader;
        printf("READER_VTABLE:");
        for (int i = 0; i < 20; i++) {
            printf(" %d=0x%05X", i,
                   rvt[i] ? (unsigned)((uintptr_t)rvt[i] - g_base) : 0);
        }
        printf("\n");
        return 0;
    }

    void** rvt = *(void***)reader;
    if (slot >= 20 || !rvt[slot]) return 1;

    printf("trying slot %d (RVA 0x%05X)\n", slot,
           (unsigned)((uintptr_t)rvt[slot] - g_base));
    fflush(stdout);

    // 只调 0 参（最安全）
    HRESULT r = ((pfn_0)rvt[slot])(reader);
    printf("slot %d 0arg -> hr=0x%08lX\n", slot, (unsigned long)r);
    return 0;
}
