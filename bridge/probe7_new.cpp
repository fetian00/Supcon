/* probe7.cpp —— 用还原出的正确签名打开真实文件
 *
 * 已还原的签名：
 *   HRESULT __stdcall Factory_CreateX(
 *       void* this, LPCWSTR path, GUID* p2, bool p3, void** ppOut);  // 5 参
 *
 *   内部：0x4C10 bool Open(this, LPCWSTR path, GUID* p2, bool p3)
 *         → CreateFileW(path, GENERIC_READ|GENERIC_WRITE, 0, NULL,
 *                       p3 ? 4 : 1, FILE_ATTRIBUTE_NORMAL, NULL)
 *
 * 目标：
 *   1. 正确打开 .template 文件
 *   2. dump 得到的 Reader 对象 vtable
 *   3. 找出读 Section / 读字段的方法
 */
#include <windows.h>
#include <cstdio>
#include <cstdint>

typedef HRESULT (__stdcall *pfn_CreateFactory)(void** ppOut);

// 5 参工厂方法
// 关键：这是 **__thiscall**（this 在 ecx），不是 __stdcall。
// 反汇编参数映射： [ebp+8]=path  [ebp+0xc]=guid  [ebp+0x10]=mode(byte)  [ebp+0x14]=ppOut
// MinGW 32 位没有 __thiscall 关键字，用 GCC 属性 thiscall 或手工约定。
typedef HRESULT (__thiscall *pfn_make)(
    void* self, const wchar_t* path, void* guid16,
    unsigned char mode, void** ppOut);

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

int wmain(int argc, wchar_t** argv) {
    printf("=== probe7：用正确签名打开文件 ===\n\n");

    const wchar_t* srcFile = (argc > 1) ? argv[1] :
        L"C:\\Users\\Lenovo\\Doubao\\chats\\2026-10-10\\new-chat\\"
        L"山东联泓_HMI解析\\01_HMI提取文件\\UserTemplate\\位号面板\\MANUAL块.template";

    // 检查文件存在
    DWORD attr = GetFileAttributesW(srcFile);
    printf("目标文件: %ls\n  存在: %s\n\n", srcFile,
           (attr != INVALID_FILE_ATTRIBUTES) ? "是" : "否");
    if (attr == INVALID_FILE_ATTRIBUTES) return 1;
    printf("  大小: %lu 字节\n\n", (unsigned long)(
        (GetFileSize((HANDLE)-1, nullptr), 0)));

    SetDllDirectoryW(L"C:\\Users\\Lenovo\\Desktop\\SDFF2XML工具new");
    HMODULE h = LoadLibraryW(L"SDFFD.dll");
    if (!h) { printf("LoadLibrary 失败 %lu\n", GetLastError()); return 1; }
    g_base = (uintptr_t)h;

    void* factory = nullptr;
    HRESULT hr = ((pfn_CreateFactory)GetProcAddress(h, "CreateSDFFFactory"))(&factory);
    printf("CreateSDFFFactory -> hr=0x%08lX factory=%p\n\n",
           (unsigned long)hr, factory);
    if (FAILED(hr) || !factory) return 1;

    void** fvt = *(void***)factory;

    // 用正确签名调用 [3]：path + GUID(NULL) + mode=1(OPEN_EXISTING) + &out
    printf("[调用] factory->vt[3](factory, path, NULL, 1, &obj)\n");
    void* reader = nullptr;
    fflush(stdout);
    hr = ((pfn_make)fvt[3])(factory, srcFile, nullptr, 1, &reader);
    printf("  hr=0x%08lX  reader=%p\n", (unsigned long)hr, reader);
    fflush(stdout);

    if (SUCCEEDED(hr) && reader) {
        printf("\n=== 打开成功！Reader 对象接口 ===\n");
        dump_vt("Reader", reader, 20);
    } else {
        printf("\n  打开失败，试 mode=4 (CREATE_ALWAYS)\n");
        fflush(stdout);
        void* r2 = nullptr;
        hr = ((pfn_make)fvt[3])(factory, srcFile, nullptr, 4, &r2);
        printf("  hr=0x%08lX  r2=%p\n", (unsigned long)hr, r2);
        fflush(stdout);
        if (SUCCEEDED(hr) && r2) dump_vt("对象", r2, 20);
    }

    printf("\n=== 完成 ===\n");
    return 0;
}

