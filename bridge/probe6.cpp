/* probe6.cpp —— 诊断 hook 崩溃原因
 *
 * 已知：hook 安装成功但随后调 vt[3] 崩溃。
 * 可能原因：
 *   1. CreateFileW 前 5 字节不能简单复制（指令长度 ≠ 5，被截断）
 *   2. trampoline 未正确刷新指令缓存
 *   3. hook 安装后，DLL 初始化阶段就调用 CreateFileW → 递归/冲突
 *
 * 先验证：仅安装 hook，立即卸载，不调用任何 DLL 接口。
 */
#include <windows.h>
#include <cstdio>
#include <cstdint>

int wmain() {
    printf("=== probe6：Hook 安装/卸载 存活性测试 ===\n\n");

    HMODULE k32 = GetModuleHandleW(L"kernel32.dll");
    void* cfw = (void*)GetProcAddress(k32, "CreateFileW");
    void* wf = (void*)GetProcAddress(k32, "WriteFile");
    printf("CreateFileW @ %p\n", cfw);
    printf("WriteFile    @ %p\n\n", wf);

    // dump 前 16 字节原始机器码
    printf("CreateFileW 前 16 字节: ");
    const BYTE* p = (const BYTE*)cfw;
    for (int i = 0; i < 16; i++) printf("%02X ", p[i]);
    printf("\n");
    printf("WriteFile    前 16 字节: ");
    const BYTE* q = (const BYTE*)wf;
    for (int i = 0; i < 16; i++) printf("%02X ", q[i]);
    printf("\n\n");

    // 加载 hook dll 但不安装
    HMODULE hHook = LoadLibraryW(L"hook_io.dll");
    printf("hook_io.dll = %p\n", (void*)hHook);
    if (!hHook) { printf("加载失败 %lu\n", GetLastError()); return 1; }

    auto install = (int (*)(uintptr_t))GetProcAddress(hHook, "hook_install");
    auto uninst = (void (*)())GetProcAddress(hHook, "hook_uninstall");
    printf("hook_install = %p  hook_uninstall = %p\n\n",
           (void*)install, (void*)uninst);

    if (install && uninst) {
        printf("安装 hook...\n");
        int r = install(0);
        printf("  返回 0x%X\n", r);
        printf("  现在调用 CreateFileW（应走 trampoline）...\n");
        fflush(stdout);
        HANDLE h = CreateFileW(L"hook_io.log", GENERIC_READ, FILE_SHARE_READ,
                               nullptr, OPEN_EXISTING, 0, nullptr);
        printf("  CreateFileW 返回 %p  err=%lu\n", h, GetLastError());
        if (h != INVALID_HANDLE_VALUE) CloseHandle(h);
        fflush(stdout);

        printf("卸载 hook...\n");
        uninst();
        printf("  已卸载\n");
    }

    printf("\n=== 完成 ===\n");
    return 0;
}
