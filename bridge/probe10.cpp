/* probe10.cpp —— 按官方 exe 的权威序列调用
 *
 * 从 SDFF2XMLD.exe 反汇编还原的调用序列：
 *
 *   CreateSDFFFactory(&factory)                       // 0x12F9
 *   factory->vt[4](p2, &out1)                          // 0x138F  offset 0x10
 *   out1->vt[8](&out2)                                 // 0x143B  offset 0x20
 *
 * 工厂槽 4 = 创建 Reader（2 个栈参数：[ebp+8]=p1, [ebp+0xc]=&out）
 * Reader 槽 8 = 进一步操作
 *
 * 注意：全部是 __thiscall（this 在 ecx）
 */
#include <windows.h>
#include <cstdio>
#include <cstdint>

typedef HRESULT (__stdcall *pfn_CreateFactory)(void** ppOut);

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
static void dump_vt(const char* label, void* obj, int n) {
    printf("  %s = %p\n", label, obj);
    if (!obj || !can_read(obj)) { printf("    (不可读)\n"); return; }
    void** vt = *(void***)obj;
    printf("    vtable RVA 0x%X\n", (unsigned)((uintptr_t)vt - g_base));
    for (int i = 0; i < n; i++) {
        void* f = vt[i];
        if (!f) { printf("      [%2d] NULL\n", i); continue; }
        printf("      [%2d] RVA 0x%05X%s\n", i,
               (unsigned)((uintptr_t)f - g_base),
               can_exec(f) ? "" : " (非代码)");
    }
}

// thiscall：2 个栈参数
typedef HRESULT (__thiscall *fn_2)(void* self, void* a1, void* a2);
// thiscall：1 个栈参数
typedef HRESULT (__thiscall *fn_1)(void* self, void* a1);

int wmain(int argc, wchar_t** argv) {
    printf("=== probe10：按官方 exe 序列调用 ===\n\n");

    const wchar_t* srcFile = (argc > 1) ? argv[1] :
        L"C:\\Users\\Lenovo\\Doubao\\chats\\2026-10-10\\new-chat\\"
        L"山东联泓_HMI解析\\01_HMI提取文件\\UserTemplate\\位号面板\\MANUAL块.template";
    printf("文件: %ls\n", srcFile);

    SetDllDirectoryW(L"C:\\Users\\Lenovo\\Desktop\\SDFF2XML工具");
    HMODULE h = LoadLibraryW(L"SDFFD.dll");
    if (!h) return 1;
    g_base = (uintptr_t)h;

    void* factory = nullptr;
    HRESULT hr = ((pfn_CreateFactory)GetProcAddress(h, "CreateSDFFFactory"))(&factory);
    printf("\nCreateSDFFFactory -> hr=0x%08lX factory=%p\n",
           (unsigned long)hr, factory);
    if (FAILED(hr) || !factory) return 1;
    void** fvt = *(void***)factory;

    // ---- 官方序列第一步：factory->vt[4](p1, &out) ----
    // p1 根据 exe 是 [ebp-0x18]，很可能是文件路径
    printf("\n--- factory->vt[4](path, &out) ---\n");
    void* out1 = nullptr;
    fflush(stdout);
    hr = ((fn_2)fvt[4])(factory, (void*)srcFile, &out1);
    printf("  hr=0x%08lX  out1=%p\n", (unsigned long)hr, out1);
    fflush(stdout);

    if (SUCCEEDED(hr) && out1) {
        dump_vt("vt[4] 产物", out1, 20);

        // ---- 官方序列第二步：out1->vt[8](&out2) ----
        printf("\n--- out1->vt[8](&out2) ---\n");
        void** o1vt = *(void***)out1;
        void* out2 = nullptr;
        fflush(stdout);
        HRESULT hr2 = ((fn_1)o1vt[8])(out1, &out2);
        printf("  hr=0x%08lX  out2=%p\n", (unsigned long)hr2, out2);
        fflush(stdout);
        if (SUCCEEDED(hr2) && out2) dump_vt("vt[8] 产物", out2, 20);
    } else {
        printf("\n  vt[4] 失败，试试只传 &out（p1=NULL）\n");
        void* o = nullptr;
        fflush(stdout);
        hr = ((fn_2)fvt[4])(factory, nullptr, &o);
        printf("  hr=0x%08lX  o=%p\n", (unsigned long)hr, o);
        fflush(stdout);
    }

    printf("\n=== 完成 ===\n");
    return 0;
}
