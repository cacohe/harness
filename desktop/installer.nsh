!macro customInstall
  CreateShortCut "$SMPROGRAMS\Harness.lnk" "$INSTDIR\resources\backend\HarnessBackend.exe" "" "$INSTDIR\Harness.exe"
!macroend

!macro customUnInstall
  Delete "$SMPROGRAMS\Harness.lnk"
!macroend
