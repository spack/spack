@echo off
:: Copyright Spack Project Developers. See COPYRIGHT file for details.
:: SPDX-License-Identifier: (Apache-2.0 OR MIT)

if "%~1"=="" (
    set "_spack_env_separator_exists=call "%~f0" _spack_env_separator_exists"
    set "_spack_env_varname_is_empty=call "%~f0" _spack_env_varname_is_empty"
    set "_spack_env_set=call "%~f0" _spack_env_set"
    set "_spack_env_unset=call "%~f0" _spack_env_unset"
    set "_spack_env_append=call "%~f0" _spack_env_append"
    set "_spack_env_prepend=call "%~f0" _spack_env_prepend"
    set "_spack_env_remove_value=call "%~f0" _spack_env_remove_value"
    set "_spack_env_remove_first=call "%~f0" _spack_env_remove_first"
    set "_spack_env_remove_last=call "%~f0" _spack_env_remove_last"
    set "_spack_env_prune_duplicates=call "%~f0" _spack_env_prune_duplicates"
    echo Spack environment functions loaded into the current shell context.
    exit /b 0
)

:: Dispatcher: Route to the requested "function" label
:: Interpret initial script arg as function
goto :%~1

:: -----------------------------------------------------------------------------
:: FUNCTIONS
:: Note: Arguments start at %2 because %1 is the function name
:: -----------------------------------------------------------------------------

:_spack_env_separator_exists
if "%~2"=="" (
    echo Missing argument: separator
    exit /b 1
)
exit /b 0

:_spack_env_varname_is_empty
call set "_spack_env_val=%%%~2%%"
if not defined val exit /b 0
exit /b 1

:_spack_env_set
set "%~2=%~3"
exit /b 0

:_spack_env_unset
set "%~2="
exit /b 0

:_spack_env_append
set "_spack_env_varname=%~2"
set "_spack_env_value=%~3"
set "_spack_env_sep=%~4"
call :_spack_env_separator_exists "" "%_spack_env_sep%" || exit /b 1

call set "_spack_env_current=%%%_spack_env_varname%%%"
if not defined current (
    set "%_spack_env_varname%=%_spack_env_value%"
) else (
    set "%_spack_env_varname%=%current%%_spack_env_sep%%_spack_env_value%"
)
exit /b 0

:_spack_env_prepend
set "_spack_env_varname=%~2"
set "_spack_env_value=%~3"
set "_spack_env_sep=%~4"
call :_spack_env_separator_exists "" "%_spack_env_sep%" || exit /b 1

call set "_spack_env_current=%%%_spack_env_varname%%%"
if not defined current (
    set "%_spack_env_varname%=%_spack_env_value%"
) else (
    set "%_spack_env_varname%=%_spack_env_value%%_spack_env_sep%%current%"
)
exit /b 0

:_spack_env_remove_value
set "_spack_env_varname=%~2"
set "_spack_env_value=%~3"
set "_spack_env_sep=%~4"
call :_spack_env_separator_exists "" "%_spack_env_sep%" || exit /b 1

call set "_spack_env_current=%%%_spack_env_varname%%%"
if not defined current exit /b 0

setlocal EnableDelayedExpansion
:: CMD hack: replace dynamic separators with " " to iterate over the list natively
set "_spack_env_work=!current:%_spack_env_sep%=" "!"
set "_spack_env_work="!_spack_env_work!""
set "_spack_env_accum="

for %%A in (!_spack_env_work!) do (
    set "_spack_env_item=%%~A"
    :: Strict case-sensitive match like Bash
    if not "!_spack_env_item!"=="%_spack_env_value%" (
        if not defined accum (
            set "_spack_env_accum=!_spack_env_item!"
        ) else (
            set "_spack_env_accum=!_spack_env_accum!%_spack_env_sep%!_spack_env_item!"
        )
    )
)
goto :export_and_exit

:_spack_env_remove_first
set "_spack_env_varname=%~2"
set "_spack_env_value=%~3"
set "_spack_env_sep=%~4"
call :_spack_env_separator_exists "" "%_spack_env_sep%" || exit /b 1

call set "_spack_env_current=%%%_spack_env_varname%%%"
if not defined current exit /b 0

setlocal EnableDelayedExpansion
set "_spack_env_work=!current:%_spack_env_sep%=" "!"
set "_spack_env_work="!_spack_env_work!""
set "_spack_env_accum="
set "_spack_env_done=0"

for %%A in (!_spack_env_work!) do (
    set "_spack_env_item=%%~A"
    set "_spack_env_match=0"
    if "!_spack_env_done!"=="0" if "!_spack_env_item!"=="%_spack_env_value%" (
        set "_spack_env_done=1"
        set "_spack_env_match=1"
    )
    if "!_spack_env_match!"=="0" (
        if not defined accum (
            set "_spack_env_accum=!_spack_env_item!"
        ) else (
            set "_spack_env_accum=!_spack_env_accum!%_spack_env_sep%!_spack_env_item!"
        )
    )
)
goto :export_and_exit

:_spack_env_remove_last
set "_spack_env_varname=%~2"
set "_spack_env_value=%~3"
set "_spack_env_sep=%~4"
call :_spack_env_separator_exists "" "%_spack_env_sep%" || exit /b 1

call set "_spack_env_current=%%%_spack_env_varname%%%"
if not defined current exit /b 0

setlocal EnableDelayedExpansion
set "_spack_env_work=!current:%_spack_env_sep%=" "!"
set "_spack_env_work="!_spack_env_work!""

set "_spack_env_index=0"
set "_spack_env_last_match=-1"
for %%A in (!_spack_env_work!) do (
    set "_spack_env_item=%%~A"
    if "!_spack_env_item!"=="%_spack_env_value%" set "_spack_env_last_match=!_spack_env_index!"
    set /a index+=1
)

set "_spack_env_accum="
set "_spack_env_index=0"
for %%A in (!_spack_env_work!) do (
    set "_spack_env_item=%%~A"
    set "_spack_env_skip=0"
    if "!_spack_env_index!"=="!_spack_env_last_match!" set "_spack_env_skip=1"
    if "!_spack_env_skip!"=="0" (
        if not defined accum (
            set "_spack_env_accum=!_spack_env_item!"
        ) else (
            set "_spack_env_accum=!_spack_env_accum!%_spack_env_sep%!_spack_env_item!"
        )
    )
    set /a index+=1
)
goto :export_and_exit

:_spack_env_prune_duplicates
set "_spack_env_varname=%~2"
set "_spack_env_sep=%~3"
call :_spack_env_separator_exists "" "%_spack_env_sep%" || exit /b 1

call set "_spack_env_current=%%%_spack_env_varname%%%"
if not defined current exit /b 0

setlocal EnableDelayedExpansion
set "_spack_env_work=!current:%_spack_env_sep%=" "!"
set "_spack_env_work="!_spack_env_work!""
set "_spack_env_accum="

for %%A in (!_spack_env_work!) do (
    set "_spack_env_item=%%~A"
    if not defined accum (
        set "_spack_env_accum=!_spack_env_item!"
    ) else (
        set "_spack_env_check=%_spack_env_sep%!_spack_env_accum!%_spack_env_sep%"
        set "_spack_env_search=%_spack_env_sep%!_spack_env_item!%_spack_env_sep%"
        set "_spack_env_found=0"
        
        rem eol= is required: the default eol char for FOR /F is ";", which is also
        rem the Windows path separator, so !_spack_env_search! would be skipped as a comment.
        for /f "eol= delims=" %%S in ("!_spack_env_search!") do (
            if not "!_spack_env_check!"=="!check:%%S=!" set "_spack_env_found=1"
        )
        
        if "!_spack_env_found!"=="0" (
            set "_spack_env_accum=!_spack_env_accum!%_spack_env_sep%!_spack_env_item!"
        )
    )
)
goto :export_and_exit

:export_and_exit
if not defined accum (
    endlocal
    set "%_spack_env_varname%="
    exit /b 0
)
for /f "delims=" %%V in ("!_spack_env_accum!") do (
    endlocal
    set "%_spack_env_varname%=%%V"
)
exit /b 0
