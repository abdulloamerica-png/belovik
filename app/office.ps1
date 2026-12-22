# Перевод файлов через Microsoft Word / Excel (работает без окон, в фоне).
# Вызов: powershell -NoProfile -ExecutionPolicy Bypass -File office.ps1 <вид> <откуда> <куда>
#   pdf2docx  : PDF  -> Word (.docx)
#   word2pdf  : Word (.doc, .docx, .rtf, .odt, .txt) -> PDF
#   excel2pdf : Excel (.xls, .xlsx, .csv, .ods) -> PDF
param([string]$kind, [string]$src, [string]$dst)
$ErrorActionPreference = 'Stop'
if ($kind -eq 'pdf2docx' -or $kind -eq 'word2pdf') {
    $w = New-Object -ComObject Word.Application
    $w.Visible = $false
    $w.DisplayAlerts = 0
    try {
        $d = $w.Documents.Open($src, $false, $true, $false)
        if ($kind -eq 'pdf2docx') { $d.SaveAs2($dst, 16) } else { $d.ExportAsFixedFormat($dst, 17) }
        $d.Close(0)
    } finally {
        $w.Quit()
        [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($w)
    }
} elseif ($kind -eq 'excel2pdf') {
    $x = New-Object -ComObject Excel.Application
    $x.Visible = $false
    $x.DisplayAlerts = $false
    try {
        $b = $x.Workbooks.Open($src, 0, $true)
        $b.ExportAsFixedFormat(0, $dst)
        $b.Close($false)
    } finally {
        $x.Quit()
        [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($x)
    }
} else {
    throw "unknown kind $kind"
}
Write-Output "OK"
