# Disassembles DXBC shader functions of dwmcore.dll, addressed by the RVAs that
# `dwmgamma.exe check -v` and `dwmgamma.exe candidates` print. Read-only: the DLL is read
# from disk, no process is opened, and files are written only with -OutDir.
#
#   .\tools\disasm.ps1 -Rva 0x38f008,0x38f594                  # print the disassembly
#   .\tools\disasm.ps1 -Rva 0x38f008 -OutDir $env:TEMP\dxbc    # write 38f008.asm instead
#
# Give each RVA with its 0x prefix, as printed: a bare number is taken as decimal.
param(
    [Parameter(Mandatory)][uint32[]]$Rva,
    [string]$Dll = "$env:windir\System32\dwmcore.dll",
    [string]$OutDir
)
$ErrorActionPreference = 'Stop'

Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public static class D3DC {
  [DllImport("d3dcompiler_47.dll")]
  public static extern int D3DDisassemble(byte[] src, UIntPtr size, uint flags, string comments, out IntPtr blob);
  [ComImport, Guid("8BA5FB08-5195-40e2-AC58-0D989C3A0102"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  public interface ID3DBlob { [PreserveSig] IntPtr GetBufferPointer(); [PreserveSig] UIntPtr GetBufferSize(); }
  public static string Dis(byte[] b) {
    IntPtr p; int hr = D3DDisassemble(b, (UIntPtr)b.Length, 0, null, out p);
    if (hr != 0) throw new InvalidOperationException("D3DDisassemble failed: HRESULT 0x" + hr.ToString("X8"));
    var blob = (ID3DBlob)Marshal.GetObjectForIUnknown(p);
    string text = Marshal.PtrToStringAnsi(blob.GetBufferPointer(), (int)blob.GetBufferSize()).TrimEnd('\0');
    Marshal.Release(p);
    return text;
  }
}
"@

$image = [IO.File]::ReadAllBytes((Resolve-Path -LiteralPath $Dll).ProviderPath)
$pe = if ($image.Length -gt 0x40 -and $image[0] -eq 0x4D -and $image[1] -eq 0x5A) { [BitConverter]::ToInt32($image, 0x3C) } else { -1 }
if ($pe -lt 0 -or $pe + 26 -gt $image.Length -or [BitConverter]::ToUInt32($image, $pe) -ne 0x4550 -or
    [BitConverter]::ToUInt16($image, $pe + 24) -ne 0x20B) { throw "$Dll is not a PE32+ image" }
$sectionCount = [BitConverter]::ToUInt16($image, $pe + 6)
$sectionTable = $pe + 24 + [BitConverter]::ToUInt16($image, $pe + 20)
if ($sectionTable + 40 * $sectionCount -gt $image.Length) { throw "$Dll has a truncated section table" }

# Every RVA is located and checked before anything is disassembled.
$functions = foreach ($r in $Rva) {
    $name = '0x{0:x6}' -f $r
    $start = -1     # file offset of the RVA
    $limit = 0      # file offset where its section's data ends
    for ($i = 0; $i -lt $sectionCount; $i++) {
        $s = $sectionTable + 40 * $i
        [long]$virtualSize = [BitConverter]::ToUInt32($image, $s + 8)
        [long]$virtualAddress = [BitConverter]::ToUInt32($image, $s + 12)
        [long]$rawSize = [BitConverter]::ToUInt32($image, $s + 16)
        [long]$rawOffset = [BitConverter]::ToUInt32($image, $s + 20)
        if ($r -ge $virtualAddress -and $r -lt $virtualAddress + [Math]::Max($virtualSize, $rawSize)) {
            $start = $rawOffset + $r - $virtualAddress
            $limit = [Math]::Min($rawOffset + $rawSize, $image.Length)
            break
        }
    }
    if ($start -lt 0) { throw "RVA $name is not inside any section of $Dll" }
    if ($start + 32 -gt $limit) { throw "RVA $name is beyond the data its section has in the file" }
    if ([Text.Encoding]::ASCII.GetString($image, $start, 4) -ne 'DXBC') { throw "RVA $name is not the start of a DXBC container" }
    [long]$size = [BitConverter]::ToUInt32($image, $start + 24)
    if ($size -lt 32 -or $start + $size -gt $limit) { throw "The DXBC container at RVA $name has an impossible size ($size)" }
    $bytes = New-Object byte[] $size
    [Array]::Copy($image, $start, $bytes, 0, $size)
    [pscustomobject]@{ Name = $name; Bytes = $bytes }
}

if ($OutDir) { $directory = (New-Item -ItemType Directory -Force $OutDir).FullName }
foreach ($f in $functions) {
    $text = [D3DC]::Dis($f.Bytes)
    if (!$OutDir) {
        "; ---- rva $($f.Name), $($f.Bytes.Length) bytes ----"
        $text
        continue
    }
    $file = Join-Path $directory ($f.Name.Substring(2) + '.asm')
    [IO.File]::WriteAllText($file, $text)
    "$($f.Name): $($f.Bytes.Length) bytes -> $file"
}
