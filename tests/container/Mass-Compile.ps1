. $PSScriptRoot\Common.ps1
Invoke-Cli 'mass compile cold' '-OperationName MassCompile -DirectoryToCompile "C:\ws\lunit\astemes-string-diff-utils"'
Invoke-Cli 'mass compile again' '-OperationName MassCompile -DirectoryToCompile "C:\ws\lunit\astemes-string-diff-utils"'
