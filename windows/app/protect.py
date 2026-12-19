"""Save working metadata with Windows current-user protection and path binding."""
from ctypes import Structure,c_ulong,c_void_p,byref,create_string_buffer,cast,string_at,windll,WinError
class Blob(Structure):
    _fields_=[("size",c_ulong),("ptr",c_void_p)]
def crypt(raw,context,encrypt):
    buf=create_string_buffer(raw)
    salt=create_string_buffer(context)
    data=Blob(len(raw),cast(buf,c_void_p))
    entropy=Blob(len(context),cast(salt,c_void_p))
    out=Blob()
    fn=windll.crypt32.CryptProtectData if encrypt else windll.crypt32.CryptUnprotectData
    if not fn(byref(data),None,byref(entropy),None,None,1,byref(out)):
        raise WinError()
    try: return string_at(out.ptr,out.size)
    finally: windll.kernel32.LocalFree(c_void_p(out.ptr))
