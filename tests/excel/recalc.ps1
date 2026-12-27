# Opens workbooks in one hidden Excel, changes input cells, recalculates, and writes every value to a JSON file.
# Closes only the Excel it started. Workbooks are opened read-only and never saved.
param([string]$Jobs, [string]$Out)
$ErrorActionPreference = "Stop"
function Get-Column([int]$n) { $s = ""; while ($n -gt 0) { $m = ($n - 1) % 26; $s = [char](65 + $m) + $s; $n = [math]::Floor(($n - $m) / 26) }; $s }
$excel = New-Object -ComObject Excel.Application
$results = New-Object Collections.ArrayList
try {
    $excel.Visible = $false; $excel.DisplayAlerts = $false; $excel.AutomationSecurity = 3
    foreach ($job in (Get-Content -Raw -Encoding UTF8 $Jobs | ConvertFrom-Json)) {
        $book = $excel.Workbooks.Open($job.path, 0, $true)
        foreach ($c in $job.changes) { $book.Worksheets.Item($c.sheet).Range($c.cell).Value2 = [double]$c.value }
        $excel.CalculateFull()
        $cells = @{}
        foreach ($s in $book.Worksheets) {
            $u = $s.UsedRange; $grid = $u.Value2; $top = $u.Row; $left = $u.Column; $rows = $u.Rows.Count; $cols = $u.Columns.Count
            for ($col = 1; $col -le $cols; $col++) {
                $name = Get-Column ($left + $col - 1)
                for ($row = 1; $row -le $rows; $row++) {
                    $v = $grid[$row, $col]
                    if ($null -ne $v) { $cells["$($s.Name)!$name$($top + $row - 1)"] = $(if ($v -is [int]) { "#ERROR" } else { $v }) }
                }
            }
        }
        if ($job.pdf) { $book.ExportAsFixedFormat(0, $job.pdf) }
        [void]$results.Add($cells)
        $book.Close($false)
    }
    [IO.File]::WriteAllText($Out, (ConvertTo-Json -InputObject $results -Depth 4 -Compress), (New-Object Text.UTF8Encoding $false))
} finally { $excel.Quit(); [void][Runtime.InteropServices.Marshal]::ReleaseComObject($excel) }
