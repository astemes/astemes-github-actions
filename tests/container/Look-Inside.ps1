Get-ChildItem 'C:\Program Files\National Instruments', 'C:\Program Files (x86)\National Instruments' | ForEach-Object FullName
nipkg list-installed | Select-String -Pattern 'labview|app-builder|application-builder|runtime|daqmx|visa|analyzer|vipm' | Select-Object -First 80 | ForEach-Object Line
nipkg feed-list
Get-Content 'C:\Program Files\National Instruments\LabVIEW 2026\LabVIEW.ini'
Get-Content 'C:\Program Files (x86)\National Instruments\Shared\LabVIEW CLI\LabVIEWCLI.ini'
Get-ChildItem 'C:\Program Files (x86)\National Instruments\Shared\LabVIEW CLI\Operations', 'C:\Program Files\National Instruments\LabVIEW 2026\vi.lib\AppBuilder' -ErrorAction SilentlyContinue | ForEach-Object FullName | Select-Object -First 40
