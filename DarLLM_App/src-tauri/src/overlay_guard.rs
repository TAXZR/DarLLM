//! Keeps the code of overlay programs (frame counters, recorders) out of the window.
//!
//! RivaTuner enters every program that has a window, through a global Windows hook, and
//! crashes inside WebView2, which draws ours. Windows can refuse such hooks (the "extension
//! point" policy, which Edge turns on for itself). WebView2 does not turn it on for its main
//! process, and does not inherit it from us: it has to be given when that process is made.
//! WebView2 has no setting for that, so its two calls that make the process pass through here.
//!
//! Nothing outside DarLLM is changed. If a call here fails, the window opens as it would have.

use std::ffi::{c_void, CStr};
use std::mem::{size_of, transmute, zeroed};
use std::ptr::{addr_of, null, null_mut};

use windows_sys::core::{BOOL, PCWSTR, PWSTR};
use windows_sys::Win32::Foundation::UNICODE_STRING;
use windows_sys::Win32::Security::SECURITY_ATTRIBUTES;
use windows_sys::Win32::System::Diagnostics::Debug::{IMAGE_DIRECTORY_ENTRY_IMPORT, IMAGE_NT_HEADERS64};
use windows_sys::Win32::System::LibraryLoader::{GetModuleHandleA, GetProcAddress};
use windows_sys::Win32::System::Memory::{VirtualProtect, PAGE_READWRITE};
use windows_sys::Win32::System::SystemServices::{IMAGE_DOS_HEADER, IMAGE_IMPORT_DESCRIPTOR, IMAGE_ORDINAL_FLAG64};
use windows_sys::Win32::System::Threading::{
    CreateProcessW, DeleteProcThreadAttributeList, InitializeProcThreadAttributeList, ProcessExtensionPointDisablePolicy,
    SetProcessMitigationPolicy, UpdateProcThreadAttribute, EXTENDED_STARTUPINFO_PRESENT, LPPROC_THREAD_ATTRIBUTE_LIST,
    PROCESS_INFORMATION, PROC_THREAD_ATTRIBUTE_MITIGATION_POLICY, STARTUPINFOEXW, STARTUPINFOW,
};

/// The part of WebView2 that runs inside DarLLM and starts the rest.
const STARTER: &str = "EmbeddedBrowserWebView.dll";
const WEBVIEW: &str = "msedgewebview2.exe";
/// PROCESS_CREATION_MITIGATION_POLICY_EXTENSION_POINT_DISABLE_ALWAYS_ON
static NO_GLOBAL_HOOKS: u64 = 1 << 32;

/// Call before the window is made.
pub fn start() {
    unsafe {
        let flags: u32 = 1; // DisableExtensionPoints
        SetProcessMitigationPolicy(ProcessExtensionPointDisablePolicy, addr_of!(flags).cast(), size_of::<u32>());

        // Windows tells us when it has loaded a library and has not run it yet.
        let Some(register) = GetProcAddress(GetModuleHandleA(c"ntdll.dll".as_ptr().cast()), c"LdrRegisterDllNotification".as_ptr().cast())
        else {
            return;
        };
        let register: RegisterNotification = transmute(register);
        let mut cookie = null_mut();
        register(0, on_library, null(), &mut cookie);
    }
}

type OnLibrary = unsafe extern "system" fn(u32, *const LoadedLibrary, *const c_void);
type RegisterNotification = unsafe extern "system" fn(u32, OnLibrary, *const c_void, *mut *mut c_void) -> i32;
const LOADED: u32 = 1;

#[repr(C)]
struct LoadedLibrary {
    flags: u32,
    full_name: *const UNICODE_STRING,
    name: *const UNICODE_STRING,
    base: *mut u8,
    size: u32,
}

unsafe extern "system" fn on_library(reason: u32, library: *const LoadedLibrary, _: *const c_void) {
    if reason != LOADED {
        return;
    }
    let name = &*(*library).name;
    let name = std::slice::from_raw_parts(name.Buffer, usize::from(name.Length) / 2);
    if String::from_utf16_lossy(name).eq_ignore_ascii_case(STARTER) {
        redirect((*library).base, c"InitializeProcThreadAttributeList", with_room_for_policy as *const () as usize);
        redirect((*library).base, c"CreateProcessW", create_process as *const () as usize);
    }
}

/// Points the library's own import of a function at ours. Only that library sees the change.
unsafe fn redirect(base: *mut u8, function: &CStr, ours: usize) -> bool {
    let header = &*base.cast::<IMAGE_DOS_HEADER>();
    let header = &*base.offset(header.e_lfanew as isize).cast::<IMAGE_NT_HEADERS64>();
    let imports = header.OptionalHeader.DataDirectory[usize::from(IMAGE_DIRECTORY_ENTRY_IMPORT)].VirtualAddress;
    if imports == 0 {
        return false;
    }
    let mut from = base.add(imports as usize).cast::<IMAGE_IMPORT_DESCRIPTOR>();
    while (*from).Name != 0 {
        let names = (*from).Anonymous.OriginalFirstThunk;
        if names != 0 {
            let mut name = base.add(names as usize).cast::<u64>();
            let mut address = base.add((*from).FirstThunk as usize).cast::<usize>();
            while *name != 0 {
                // An import by name points at a two-byte hint and then the name.
                if *name & IMAGE_ORDINAL_FLAG64 == 0 && CStr::from_ptr(base.add(*name as usize + 2).cast()) == function {
                    let mut before = 0;
                    if VirtualProtect(address.cast(), size_of::<usize>(), PAGE_READWRITE, &mut before) == 0 {
                        return false;
                    }
                    address.write_volatile(ours);
                    VirtualProtect(address.cast(), size_of::<usize>(), before, &mut before);
                    return true;
                }
                name = name.add(1);
                address = address.add(1);
            }
        }
        from = from.add(1);
    }
    false
}

/// WebView2 makes its list of start options exactly as long as it needs. Ours is one more.
unsafe extern "system" fn with_room_for_policy(list: LPPROC_THREAD_ATTRIBUTE_LIST, count: u32, flags: u32, size: *mut usize) -> BOOL {
    InitializeProcThreadAttributeList(list, count + 1, flags, size)
}

unsafe fn add_policy(list: LPPROC_THREAD_ATTRIBUTE_LIST) -> bool {
    let policy = PROC_THREAD_ATTRIBUTE_MITIGATION_POLICY as usize;
    UpdateProcThreadAttribute(list, 0, policy, addr_of!(NO_GLOBAL_HOOKS).cast(), size_of::<u64>(), null_mut(), null()) != 0
}

unsafe fn is_webview(program: PCWSTR, command: PWSTR) -> bool {
    [program, command.cast_const()].into_iter().any(|text| {
        if text.is_null() {
            return false;
        }
        let length = (0..).take_while(|&at| *text.add(at) != 0).count();
        String::from_utf16_lossy(std::slice::from_raw_parts(text, length)).to_ascii_lowercase().contains(WEBVIEW)
    })
}

#[allow(clippy::too_many_arguments)]
unsafe extern "system" fn create_process(
    program: PCWSTR,
    command: PWSTR,
    process_security: *const SECURITY_ATTRIBUTES,
    thread_security: *const SECURITY_ATTRIBUTES,
    inherit: BOOL,
    flags: u32,
    environment: *const c_void,
    folder: PCWSTR,
    startup: *const STARTUPINFOW,
    made: *mut PROCESS_INFORMATION,
) -> BOOL {
    let create = |flags, startup| {
        CreateProcessW(program, command, process_security, thread_security, inherit, flags, environment, folder, startup, made)
    };
    if !is_webview(program, command) {
        return create(flags, startup);
    }
    if flags & EXTENDED_STARTUPINFO_PRESENT != 0 {
        let list = (*startup.cast::<STARTUPINFOEXW>()).lpAttributeList;
        if !list.is_null() {
            add_policy(list);
            return create(flags, startup);
        }
    }

    let mut size = 0;
    InitializeProcThreadAttributeList(null_mut(), 1, 0, &mut size);
    let mut room = vec![0usize; size.div_ceil(size_of::<usize>())];
    let list: LPPROC_THREAD_ATTRIBUTE_LIST = room.as_mut_ptr().cast();
    if InitializeProcThreadAttributeList(list, 1, 0, &mut size) == 0 {
        return create(flags, startup);
    }
    let mut extended: STARTUPINFOEXW = zeroed();
    extended.StartupInfo = *startup;
    extended.StartupInfo.cb = size_of::<STARTUPINFOEXW>() as u32;
    extended.lpAttributeList = list;
    let result = if add_policy(list) {
        create(flags | EXTENDED_STARTUPINFO_PRESENT, addr_of!(extended).cast())
    } else {
        create(flags, startup)
    };
    DeleteProcThreadAttributeList(list);
    result
}

#[cfg(test)]
mod tests {
    use super::*;
    use windows_sys::Win32::Foundation::CloseHandle;
    use windows_sys::Win32::System::Threading::{GetProcessMitigationPolicy, TerminateProcess, CREATE_NO_WINDOW, CREATE_SUSPENDED};

    /// Starts a stopped process and says whether global hooks are refused in it.
    unsafe fn refuses_hooks(command: &str, list: LPPROC_THREAD_ATTRIBUTE_LIST) -> bool {
        let mut command: Vec<u16> = command.encode_utf16().chain([0]).collect();
        let mut startup: STARTUPINFOEXW = zeroed();
        startup.StartupInfo.cb = size_of::<STARTUPINFOW>() as u32;
        let mut flags = CREATE_SUSPENDED | CREATE_NO_WINDOW;
        if !list.is_null() {
            startup.StartupInfo.cb = size_of::<STARTUPINFOEXW>() as u32;
            startup.lpAttributeList = list;
            flags |= EXTENDED_STARTUPINFO_PRESENT;
        }
        let mut made: PROCESS_INFORMATION = zeroed();
        let done = create_process(
            null(), command.as_mut_ptr(), null(), null(), 0, flags, null(), null(), addr_of!(startup).cast(), &mut made,
        );
        assert_ne!(done, 0);
        let mut policy = 0u32;
        let read = GetProcessMitigationPolicy(made.hProcess, ProcessExtensionPointDisablePolicy, (&raw mut policy).cast(), 4);
        TerminateProcess(made.hProcess, 0);
        CloseHandle(made.hThread);
        CloseHandle(made.hProcess);
        assert_ne!(read, 0);
        policy & 1 == 1
    }

    #[test]
    fn only_webview_is_started_with_the_policy() {
        unsafe {
            assert!(refuses_hooks("cmd.exe /c rem msedgewebview2.exe", null_mut()));
            assert!(!refuses_hooks("cmd.exe /c rem", null_mut()));
        }
    }

    #[test]
    fn the_policy_fits_beside_the_options_of_the_caller() {
        unsafe {
            let mut size = 0;
            with_room_for_policy(null_mut(), 1, 0, &mut size);
            let mut room = vec![0usize; size.div_ceil(size_of::<usize>())];
            let list: LPPROC_THREAD_ATTRIBUTE_LIST = room.as_mut_ptr().cast();
            assert_ne!(with_room_for_policy(list, 1, 0, &mut size), 0);
            assert!(refuses_hooks("cmd.exe /c rem msedgewebview2.exe", list));
        }
    }

    #[test]
    fn an_import_is_found_by_its_name() {
        unsafe {
            let this = GetModuleHandleA(null()).cast();
            // The real address: our own name for it leads through the import being changed.
            let kernel = GetModuleHandleA(c"kernel32.dll".as_ptr().cast());
            let real = GetProcAddress(kernel, c"CreateProcessW".as_ptr().cast()).unwrap();
            assert!(redirect(this, c"CreateProcessW", real as *const () as usize));
            assert!(!redirect(this, c"NoSuchFunction", 0));
        }
    }
}
