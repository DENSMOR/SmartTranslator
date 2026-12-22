Write-Host "Installing Windows OCR language packs..."
foreach ($name in @("Language.OCR~~~ru-RU~0.0.1.0", "Language.OCR~~~en-US~0.0.1.0")) {
    $cap = Get-WindowsCapability -Online -Name $name
    if ($cap.State -eq "Installed") {
        Write-Host "$name - already installed"
    } else {
        Write-Host "$name - installing..."
        Add-WindowsCapability -Online -Name $name | Out-Null
        Write-Host "$name - installed"
    }
}
Read-Host "Done. Restart SmartTranslator. Press Enter to close"
