/* 阶段 1 探针：逆向 SDFFD.dll 的接口
 *
 * 目标：
 *   1. LoadLibrary("SDFFD.dll") 成功
 *   2. GetProcAddress 拿到 4 个导出函数
 *   3. 调用 CreateSDFFFactory / CreateObjectFactory，看返回什么
 *   4. 若返回 C++ 对象指针，dump 其 vtable 前 N 个槽位地址
 *
 * 安全策略（MinGW 无 SEH __except）：
 *   · 每次读指针前用 IsBadReadPtr / VirtualQuery 校验
 *   · 避免直接访问非法地址导致整个探针崩溃
 *
 * 编译（MSYS2 MINGW32 环境）：
 *   g++ probe1.cpp -o probe1.exe -static -municode
 */
#include <windows.h>
#include <cstdio>
#include <cstdint>

typedef void* (__stdcall *pfn_void_ret)();

// 安全探测：地址是否可读
static bool can_read(const void* p, size_t n = 4) {
    if (!p) return false;
    MEMORY_BASIC_INFORMATION mbi;
    if (VirtualQuery(p, &mbi, sizeof(mbi)) == 0) return false;
    if (mbi.State != MEM_COMMIT) return false;
    DWORD prot = mbi.Protect;
    if (prot & PAGE_NOACCESS || prot & PAGE_GUARD) return false;
    return (prot & (PAGE_READONLY | PAGE_READWRITE | PAGE_WRITECOPY |
                    PAGE_EXECUTE_READ | PAGE_EXECUTE_READWRITE |
                    PAGE_EXECUTE_WRITECOPY)) != 0;
}

// 安全探测：地址是否可执行
static bool can_exec(const void* p) {
    if (!p) return false;
    MEMORY_BASIC_INFORMATION mbi;
    if (VirtualQuery(p, &mbi, sizeof(mbi)) == 0) return false;
    if (mbi.State != MEM_COMMIT) return false;
    DWORD prot = mbi.Protect;
    return (prot & (PAGE_EXECUTE | PAGE_EXECUTE_READ |
                    PAGE_EXECUTE_READWRITE | PAGE_EXECUTE_WRITECOPY)) != 0;
}

static void dump_vtable(const char* label, void* obj, int n = 24) {
    printf("  %s = %p\n", label, obj);
    if (!obj) return;

    if (!can_read(obj, 4)) {
        printf("    ⚠ 对象地址不可读，可能不是指针\n");
        return;
    }

    uintptr_t vptr = *(uintptr_t*)obj;
    void** vtbl = (void**)vptr;
    printf("    vtable @ %p\n", (void*)vtbl);

    if (!can_read(vtbl, n * 4)) {
        printf("    ⚠ vtable 不可读\n");
        return;
    }

    printf("    前 %d 个槽位:\n", n);
    for (int i = 0; i < n; i++) {
        void* fn = vtbl[i];
        const char* tag = "";
        if (!fn) tag = " NULL";
        else if (can_exec(fn)) tag = " <code>";
        else tag = " <?>";
        printf("      [%2d] %p%s\n", i, fn, tag);
    }
}

int wmain(int argc, wchar_t** argv) {
    printf("=== SDFFD.dll 接口探针 ===\n");
    printf("进程位数: %d\n\n", (int)(sizeof(void*) * 8));

    // DLL 依赖同目录的 debug 运行时，必须先设搜索目录
    const wchar_t* dllDir = L"C:\\Users\\Lenovo\\Desktop\\SDFF2XML工具";
    SetDllDirectoryW(dllDir);

    HMODULE h = LoadLibraryW(L"SDFFD.dll");
    if (!h) {
        printf("LoadLibrary 失败: GetLastError=%lu\n", GetLastError());
        return 1;
    }
    printf("LoadLibrary OK  h=%p\n\n", (void*)h);

    const char* names[] = {
        "CreateSDFFFactory", "CreateObjectFactory",
        "MakeObjectFromMemory", "MakeObjectFromSection"
    };
    void* fns[4] = {nullptr};
    for (int i = 0; i < 4; i++) {
        fns[i] = (void*)GetProcAddress(h, names[i]);
        printf("GetProcAddress(%-24s) = %p\n", names[i], fns[i]);
    }

    printf("\n=== 调用 CreateSDFFFactory() ===\n");
    if (fns[0]) {
        // 先按无参数调用
        pfn_void_ret fn = (pfn_void_ret)fns[0];
        void* r = fn();
        dump_vtable("返回值", r, 16);
    }

    printf("\n=== 调用 CreateObjectFactory() ===\n");
    if (fns[1]) {
        pfn_void_ret fn = (pfn_void_ret)fns[1];
        void* r = fn();
        dump_vtable("返回值", r, 16);
    }

    FreeLibrary(h);
    printf("\n=== 完成 ===\n");
    return 0;
}
