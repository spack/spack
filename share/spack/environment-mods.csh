# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)


if ( $#argv < 2 || $#argv > 4 ) then
    echo "2-4 arguments are required"
    exit 1
endif

set _spack_env_command = $argv[1]
set _spack_env_varname = $argv[2]

if ( $#argv > 2 ) then
    set _spack_env_value = "$argv[3]"
endif
if ( $#argv == 4 ) then
    set _spack_env_sep = "$argv[4]"
endif

switch ($_spack_env_command)
case _spack_env_set:
    setenv $_spack_env_varname "$_spack_env_value"
    breaksw
case _spack_env_unset:
    unsetenv $_spack_env_varname
    breaksw
case _spack_env_append:
    # set varname to value if varname is not set
    if ( ! `eval echo '$?'$_spack_env_varname` ) then
        setenv $_spack_env_varname "$_spack_env_value"
    else
        # set varname to value if varname is set but empty
        set _spack_env_var = `printenv $_spack_env_varname`
        if ( "$_spack_env_var" == "" ) then
            setenv $_spack_env_varname "$_spack_env_value"
        else
            setenv $_spack_env_varname "$_spack_env_var$_spack_env_sep$_spack_env_value"
        endif
    endif
    breaksw
case _spack_env_prepend:
    # Check if varname is not set
    if ( ! `eval echo '$?'$_spack_env_varname` ) then
        setenv $_spack_env_varname "$_spack_env_value"
    else
        # Check if varname is set but empty
        set _spack_env_var = `printenv $_spack_env_varname`
        if ( "$_spack_env_var" == "" ) then
            setenv $_spack_env_varname "$_spack_env_value"
        else
            setenv $_spack_env_varname "$_spack_env_value$_spack_env_sep$_spack_env_var"
        endif
    endif
    breaksw
case _spack_env_remove_value:
    # Check if varname is not set
    if ( ! `eval echo '$?'$_spack_env_varname` ) then
        set _spack_env_result = ""
    else
        # Check if varname is set but empty
        set _spack_env_var = `printenv $_spack_env_varname`
        if ( "$_spack_env_var" == "" ) then
            set _spack_env_result = ""
        else
            set _spack_env_var = $_spack_env_sep`printenv $_spack_env_varname`$_spack_env_sep

            if ( "$_spack_env_sep" == "/") then
                # add delimiter escape for sed if sep is a forward slash
                set _spack_env_sep = "\/"
            endif

            set _spack_env_result = `echo $_spack_env_var | sed "s/$_spack_env_sep$_spack_env_value$_spack_env_sep/$_spack_env_sep/g" | rev | cut -c 2- | rev | cut -c 2-`
        endif
    endif

    setenv $_spack_env_varname "$_spack_env_result"
    breaksw
case _spack_env_remove_first:
    if ( ! `eval echo '$?'$_spack_env_varname` ) then
        set _spack_env_result = ""
    else
        # Check if varname is set but empty
        set _spack_env_var = `printenv $_spack_env_varname`
        if ( "$_spack_env_var" == "" ) then
            set _spack_env_result = ""
        else
            set _spack_env_var = $_spack_env_sep`printenv $_spack_env_varname`$_spack_env_sep

            if ( "$_spack_env_sep" == "/") then
                # add delimiter escape for sed if sep is a forward slash
                set _spack_env_sep = "\/"
            endif

            set _spack_env_result = `echo $_spack_env_var | sed "s/$_spack_env_sep$_spack_env_value$_spack_env_sep/$_spack_env_sep/" | rev | cut -c 2- | rev | cut -c 2-`
        endif
    endif

    setenv $_spack_env_varname "$_spack_env_result"
    breaksw
case _spack_env_remove_last:
    if ( ! `eval echo '$?'$_spack_env_varname` ) then
        set _spack_env_result = ""
    else
        # Check if varname is set but empty
        set _spack_env_var = `printenv $_spack_env_varname`
        if ( "$_spack_env_var" == "" ) then
            set _spack_env_result = ""
        else
            set _spack_env_var = $_spack_env_sep`printenv $_spack_env_varname`$_spack_env_sep

            if ( "$_spack_env_sep" == "/") then
                # add delimiter escape for sed if sep is a forward slash
                set _spack_env_sep = "\/"
            endif

            set _spack_env_result = `echo $_spack_env_var | sed "s/\(.*\)$_spack_env_sep$_spack_env_value$_spack_env_sep/\1$_spack_env_sep/" | rev | cut -c 2- | rev | cut -c 2-`
        endif
    endif

    setenv $_spack_env_varname "$_spack_env_result"
    breaksw
case _spack_env_prune_duplicates:
    # Only command that takes sep at position 3
    set _spack_env_sep = $_spack_env_value

    # This is heinous awk magic and I hate it...     for each field       print         if new       sep if not 1st field to print else ""
    set _spack_env_result = `printenv $_spack_env_varname | awk -F"$_spack_env_sep" '{for(i=1; i<=NF; i++) printf "%s", (\\!seen[$i]++? (i==1?"":FS) $i: "")}'`
    setenv $_spack_env_varname "$_spack_env_result"
    breaksw
endsw
