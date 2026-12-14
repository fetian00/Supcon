/* probe8.cpp —— 打开文件后，试探 Reader 的各槽位，定位「读 Section」

已确认：
  factory->vt[3](path, NULL, 1, &reader)  → S_OK + Reader  ✅
  全部是 __thiscall

目标：
  对 Reader 的槽位 3..15 逐个试调，找出：
    · 返回 Section 数量 / 枚举器的
    · 返回 Section 名字的
  每次调用前后打印，崩溃时能定位。
*/
#include <windows.h>
#include <cstdio>
#include <cstdint>

typedef HRESULT (__stdcall *pfn_CreateFactory)(void** ppOut);
typedef HRESULT (__thiscall *pfn_open)(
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

// 以「0 参数」方式调用槽位（thiscall: this 在 ecx，无栈参数）
static HRESULT call0(void* fn, void* self) {
    HRESULT r;
    __asm__ __volatile__ (
        "movl %1, %%ecx\n\t"
        "call *%2\n\t"
        : "=a"(r)
        : "r"(self), "r"(fn)
        : "ecx", "edx", "memory"
    );
    return r;
}

// 1 个栈参数
static HRESULT call1(void* fn, void* self, void* a1) {
    HRESULT r;
    __asm__ __volatile__ (
        "pushl %3\n\t"
        "movl %1, %%ecx\n\t"
        "call *%2\n\t"
        "addl $4, %%esp\n\t"
        : "=a"(r)
        : "r"(self), "r"(fn), "r"(a1)
        : "ecx", "edx", "memory"
    );
    return r;
}

// 2 个栈参数
static HRESULT call2(void* fn, void* self, void* a1, void* a2) {
    HRESULT r;
    __asm__ __volatile__ (
        "pushl %4\n\t"
        "pushl %3\n\t"
        "movl %1, %%ecx\n\t"
        "call *%2\n\t"
        "addl $8, %%esp\n\t"
        : "=a"(r)
        : "r"(self), "r"(fn), "r"(a1), "r"(a2)
        : "ecx", "edx", "memory"
    );
    return r;
}

int wmain() {
    printf("=== probe8：试探 Reader 方法 ===\n\n");

    const wchar_t* srcFile =
        L"C:\\Users\\Lenovo\\Doubao\\chats\\2026-10-10\\new-chat\\"
        L"山东联泓_HMI解析\\01_HMI提取文件\\UserTemplate\\位号面板\\MANUAL块.template";

    SetDllDirectoryW(L"C:\\Users\\Lenovo\\Desktop\\SDFF2XML工具");
    HMODULE h = LoadLibraryW(L"SDFFD.dll");
    if (!h) { printf("LoadLibrary 失败\n"); return 1; }
    g_base = (uintptr_t)h;

    void* factory = nullptr;
    ((pfn_CreateFactory)GetProcAddress(h, "CreateSDFFFactory"))(&factory);
    if (!factory) { printf("工厂失败\n"); return 1; }
    void** fvt = *(void***)factory;

    void* reader = nullptr;
    HRESULT hr = ((pfn_open)fvt[3])(factory, srcFile, nullptr, 1, &reader);
    printf("打开: hr=0x%08lX reader=%p\n\n", (unsigned long)hr, reader);
    if (FAILED(hr) || !reader) return 1;

    void** rvt = *(void***)reader;

    printf("=== 试探槽位 3..15（每次调用后立即刷新）===\n");
    for (int i = 3; i < 16; i++) {
        void* fn = rvt[i];
        if (!fn || !can_exec(fn)) {
            printf("[%2d] 非代码，跳过\n", i);
            continue;
        }
        printf("\n[%2d] RVA 0x%05X\n", i, (unsigned)((uintptr_t)fn - g_base));

        // A. 无参调用
        printf("    试 0参: ");
        fflush(stdout);
        HRESULT r0 = call0(fn, reader);
        printf("hr=0x%08lX\n", (unsigned long)r0);
        fflush(stdout);

        // B. 1 参（传一个缓冲区）
        unsigned char buf[512] = {0};
        printf("    试 1参(buf): ");
        fflush(stdout);
        HRESULT r1 = call1(fn, reader, buf);
        printf("hr=0x%08lX  buf[0..15]=", (unsigned long)r1);
        for (int k = 0; k < 16; k++) printf("%02X", buf[k]);
        printf("\n");
        fflush(stdout);

        // C. 2 参
        printf("    试 2参: ");
        fflush(stdout);
        HRESULT r2 = call2(fn, reader, buf, nullptr);
        printf("hr=0x%08lX\n", (unsigned long)r2);
        fflush(stdout);
    }

    printf("\n=== 完成 ===\n");
    return 0;
}
