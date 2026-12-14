/* 探针 2：分步隔离，找出崩溃点
 *
 * 步骤：
 *   1. 只 LoadLibrary，立即退出 —— 若崩，说明 DLL 初始化有问题（缺依赖）
 *   2. 只 GetProcAddress，不调用 —— 若崩，说明导出表异常
 *   3. 调用 CreateSDFFFactory 前打印进度，崩溃时能定位
 *
 * 输出用 fflush 确保崩溃前内容已写出。
 */
#include <windows.h>
#include <cstdio>

static void step(const char* msg) {
    printf("[STEP] %s\n", msg);
    fflush(stdout);
}

int wmain(int argc, wchar_t** argv) {
    int mode = (argc > 1 && argv[1][0] == L'1') ? 1
             : (argc > 1 && argv[1][0] == L'2') ? 2
             : (argc > 1 && argv[1][0] == L'3') ? 3 : 0;

    step("start");
    printf("  ptr size = %d\n", (int)(sizeof(void*) * 8));
    fflush(stdout);

    // 设置 DLL 搜索路径（debug 运行时在同目录）
    BOOL ok = SetDllDirectoryW(L"C:\\Users\\Lenovo\\Desktop\\SDFF2XML工具");
    printf("  SetDllDirectory -> %d\n", ok);
    fflush(stdout);

    step("LoadLibrary");
    HMODULE h = LoadLibraryW(L"SDFFD.dll");
    printf("  hModule = %p  err=%lu\n", (void*)h, h ? 0 : GetLastError());
    fflush(stdout);
    if (!h) return 1;

    if (mode == 1) {
        step("mode 1: load only, exit");
        FreeLibrary(h);
        return 0;
    }

    step("GetProcAddress");
    void* f = (void*)GetProcAddress(h, "CreateSDFFFactory");
    printf("  CreateSDFFFactory = %p\n", f);
    fflush(stdout);

    if (mode == 2) {
        step("mode 2: getproc only, exit");
        FreeLibrary(h);
        return 0;
    }

    // mode 3 / 0：实际调用
    step("call CreateSDFFFactory() with 0 args");
    typedef void* (*fn0)();
    step("  about to call...");
    void* r = ((fn0)f)();
    printf("  returned %p\n", r);
    fflush(stdout);

    step("done");
    FreeLibrary(h);
    return 0;
}
