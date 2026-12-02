"""Apply a protected DACL to an existing, owned Windows profile object."""

import ctypes
from contextlib import ExitStack
from ctypes import byref, wintypes

from django.core.exceptions import ImproperlyConfigured

kernel = ctypes.WinDLL("kernel32", use_last_error=True)
security = ctypes.WinDLL("advapi32", use_last_error=True)
pointer = ctypes.c_void_p
dword = wintypes.DWORD


def _function(dll, name, result, *arguments):
    function = getattr(dll, name)
    function.restype = result
    function.argtypes = arguments
    return function


open_file = _function(kernel, "CreateFileW", pointer, wintypes.LPCWSTR, dword, dword, pointer, dword, dword, pointer)
close_handle = _function(kernel, "CloseHandle", wintypes.BOOL, pointer)
free = _function(kernel, "LocalFree", pointer, pointer)
file_info = _function(kernel, "GetFileInformationByHandleEx", wintypes.BOOL, pointer, ctypes.c_int, pointer, dword)
token_info = _function(security, "GetTokenInformation", wintypes.BOOL, pointer, ctypes.c_int, pointer, dword, pointer)
get_security = _function(
    security, "GetSecurityInfo", dword, pointer, ctypes.c_int, dword, pointer, pointer, pointer, pointer, pointer
)
set_security = _function(
    security, "SetSecurityInfo", dword, pointer, ctypes.c_int, dword, pointer, pointer, pointer, pointer
)
equal_sid = _function(security, "EqualSid", wintypes.BOOL, pointer, pointer)
parse_descriptor = _function(
    security,
    "ConvertStringSecurityDescriptorToSecurityDescriptorW",
    wintypes.BOOL,
    wintypes.LPCWSTR,
    dword,
    pointer,
    pointer,
)
get_dacl = _function(security, "GetSecurityDescriptorDacl", wintypes.BOOL, pointer, pointer, pointer, pointer)

SE_FILE_OBJECT = 1
OWNER_SECURITY_INFORMATION = 1
PROTECTED_DACL_INFORMATION = 0x80000004  # PROTECTED_DACL_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION
READ_CONTROL_WRITE_DAC_ATTRIBUTES = 0x00060080
OPEN_REPARSE_POINT_BACKUP_SEMANTICS = 0x02200000
FILE_SHARE_READ_WRITE_DELETE = 7
OPEN_EXISTING = 3
FILE_ATTRIBUTE_TAG_INFO = 9
FILE_ATTRIBUTE_DIRECTORY = 0x10
FILE_ATTRIBUTE_REPARSE_POINT = 0x400


def _check(success):
    if not success:
        raise ctypes.WinError(ctypes.get_last_error())


def restrict_windows(path, mode):
    folder = mode == 0o700
    # Open the reparse point itself; inspect and protect the very same object.
    handle = open_file(
        str(path),
        READ_CONTROL_WRITE_DAC_ATTRIBUTES,
        FILE_SHARE_READ_WRITE_DELETE,
        None,
        OPEN_EXISTING,
        OPEN_REPARSE_POINT_BACKUP_SEMANTICS,
        None,
    )
    if handle == pointer(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    with ExitStack() as release:
        release.callback(close_handle, handle)
        attributes = (dword * 2)()  # FILE_ATTRIBUTE_TAG_INFO
        _check(file_info(handle, FILE_ATTRIBUTE_TAG_INFO, attributes, ctypes.sizeof(attributes)))
        if attributes[0] & FILE_ATTRIBUTE_REPARSE_POINT or bool(attributes[0] & FILE_ATTRIBUTE_DIRECTORY) != folder:
            raise ImproperlyConfigured("SafeFlow profiles require regular files and directories")

        owner, descriptor = pointer(), pointer()
        error = get_security(
            handle, SE_FILE_OBJECT, OWNER_SECURITY_INFORMATION, byref(owner), None, None, None, byref(descriptor)
        )
        if error:
            raise ctypes.WinError(error)
        release.callback(free, descriptor)

        # TokenUser starts with a pointer to the current process user's SID.
        size = dword()
        token = pointer(-4)  # GetCurrentProcessToken() pseudo-handle
        token_info(token, 1, None, 0, byref(size))
        if ctypes.get_last_error() != 122:  # ERROR_INSUFFICIENT_BUFFER
            raise ctypes.WinError(ctypes.get_last_error())
        user = ctypes.create_string_buffer(size.value)
        _check(token_info(token, 1, user, len(user), byref(size)))
        if not equal_sid(owner, pointer.from_buffer(user)):
            raise ImproperlyConfigured("SafeFlow profile credentials must belong to the current Windows user")

        flags = "OICI" if folder else ""
        sddl = f"D:P(A;{flags};FA;;;OW)(A;{flags};FA;;;SY)(A;{flags};FA;;;BA)"
        protected = pointer()
        _check(parse_descriptor(sddl, 1, byref(protected), None))
        release.callback(free, protected)
        dacl, present, defaulted = pointer(), wintypes.BOOL(), wintypes.BOOL()
        _check(get_dacl(protected, byref(present), byref(dacl), byref(defaulted)))
        if not present.value or not dacl:
            raise ImproperlyConfigured("SafeFlow requires a non-null Windows DACL")
        error = set_security(handle, SE_FILE_OBJECT, PROTECTED_DACL_INFORMATION, None, None, dacl, None)
        if error:
            raise ctypes.WinError(error)
