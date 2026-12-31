# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

# _spack_env_separator_exists sep
#
# False if separator argument was not supplied
function _spack_env_separator_exists {
    param([string]$_spack_env_sep)

    if ([string]::IsNullOrEmpty($_spack_env_sep)) {
        Write-Host "Missing argument: separator"
        return $false
    }
    return $true
}

# _spack_env_varname_is_empty varname
#
# Return whether the variable varname is unset or set to the empty string.
function _spack_env_varname_is_empty {
    param([string]$_spack_env_varname)

    $_spack_env_val = [Environment]::GetEnvironmentVariable($_spack_env_varname)
    return [string]::IsNullOrEmpty($_spack_env_val)
}

# _spack_env_set varname value
#
# Set the varname variable to value.
function _spack_env_set {
    param(
        [string]$_spack_env_varname,
        [string]$_spack_env_value
    )

    [Environment]::SetEnvironmentVariable($_spack_env_varname, $_spack_env_value)
}

# _spack_env_unset varname
#
# Unset varname in the environment.
function _spack_env_unset {
    param([string]$_spack_env_varname)

    [Environment]::SetEnvironmentVariable($_spack_env_varname, $null)
}

# _spack_env_append varname value sep
#
# Append value to the flag list in variable varname.
# The list in varname is separated by the sep character.
function _spack_env_append {
    param(
        [string]$_spack_env_varname,
        [string]$_spack_env_value,
        [string]$_spack_env_sep
    )

    if (-not (_spack_env_separator_exists $_spack_env_sep)) { return }

    if (_spack_env_varname_is_empty $_spack_env_varname) {
        _spack_env_set $_spack_env_varname $_spack_env_value
    } else {
        $_spack_env_current = [Environment]::GetEnvironmentVariable($_spack_env_varname)
        _spack_env_set $_spack_env_varname "$_spack_env_current$_spack_env_sep$_spack_env_value"
    }
}

# _spack_env_prepend varname value sep
#
# Prepend value to the flag list in variable varname.
# The list in varname is separated by the sep character.
function _spack_env_prepend {
    param(
        [string]$_spack_env_varname,
        [string]$_spack_env_value,
        [string]$_spack_env_sep
    )

    if (-not (_spack_env_separator_exists $_spack_env_sep)) { return }

    if (_spack_env_varname_is_empty $_spack_env_varname) {
        _spack_env_set $_spack_env_varname $_spack_env_value
    } else {
        $_spack_env_current = [Environment]::GetEnvironmentVariable($_spack_env_varname)
        _spack_env_set $_spack_env_varname "$_spack_env_value_spack_env_sep$_spack_env_current"
    }
}

# _spack_env_remove_value varname value sep
#
# Remove all occurrences of value from the flag list in variable varname.
# The list in varname is separated by the sep character.
function _spack_env_remove_value {
    param(
        [string]$_spack_env_varname,
        [string]$_spack_env_value,
        [string]$_spack_env_sep
    )

    if (-not (_spack_env_separator_exists $_spack_env_sep)) { return }

    $_spack_env_current = [Environment]::GetEnvironmentVariable($_spack_env_varname)
    if ([string]::IsNullOrEmpty($_spack_env_current)) { return }

    $_spack_env_parts = $current.Split([string[]]$_spack_env_sep, [System.StringSplitOptions]::None)
    
    # -cne is used for case-sensitive strict inequality to match bash
    $_spack_env_filtered = $parts | Where-Object { $_ -cne $_spack_env_value }
    $_spack_env_new_value = $_spack_env_filtered -join $_spack_env_sep

    _spack_env_set $_spack_env_varname $_spack_env_new_value
}

# _spack_env_remove_first varname value sep
#
# Remove the first value from the flag list in variable varname.
# The list in varname is separated by the sep character.
function _spack_env_remove_first {
    param(
        [string]$_spack_env_varname,
        [string]$_spack_env_value,
        [string]$_spack_env_sep
    )

    if (-not (_spack_env_separator_exists $_spack_env_sep)) { return }

    $_spack_env_current = [Environment]::GetEnvironmentVariable($_spack_env_varname)
    if ([string]::IsNullOrEmpty($_spack_env_current)) { return }

    $_spack_env_parts = $current.Split([string[]]$_spack_env_sep, [System.StringSplitOptions]::None)
    $_spack_env_done = $false
    
    $_spack_env_filtered = foreach ($_spack_env_val in $_spack_env_parts) {
        if ($_spack_env_val -cne $_spack_env_value -or $_spack_env_done) {
            $val
        } else {
            $_spack_env_done = $true
        }
    }

    $_spack_env_new_value = $_spack_env_filtered -join $_spack_env_sep
    _spack_env_set $_spack_env_varname $_spack_env_new_value
}

# _spack_env_remove_last varname value sep
#
# Remove the last value from the flag list in variable varname.
# The list in varname is separated by the sep character.
function _spack_env_remove_last {
    param(
        [string]$_spack_env_varname,
        [string]$_spack_env_value,
        [string]$_spack_env_sep
    )

    if (-not (_spack_env_separator_exists $_spack_env_sep)) { return }

    $_spack_env_current = [Environment]::GetEnvironmentVariable($_spack_env_varname)
    if ([string]::IsNullOrEmpty($_spack_env_current)) { return }

    $_spack_env_parts = $current.Split([string[]]$_spack_env_sep, [System.StringSplitOptions]::None)
    $_spack_env_lastIndex = [Array]::LastIndexOf($_spack_env_parts, $_spack_env_value)

    if ($_spack_env_lastIndex -ge 0) {
        $_spack_env_list = [System.Collections.Generic.List[string]]::new([string[]]$_spack_env_parts)
        $list.RemoveAt($_spack_env_lastIndex)
        $_spack_env_new_value = $_spack_env_list -join $_spack_env_sep
        _spack_env_set $_spack_env_varname $_spack_env_new_value
    }
}

# _spack_env_prune_duplicates varname sep
#
# Remove duplicate elements from the list in variable
# varname, preserving precedence.
#
# The list in varname is separated by the sep character.
function _spack_env_prune_duplicates {
    param(
        [string]$_spack_env_varname,
        [string]$_spack_env_sep
    )

    if (-not (_spack_env_separator_exists $_spack_env_sep)) { return }

    $_spack_env_current = [Environment]::GetEnvironmentVariable($_spack_env_varname)
    if ([string]::IsNullOrEmpty($_spack_env_current)) { return }

    $_spack_env_parts = $current.Split([string[]]$_spack_env_sep, [System.StringSplitOptions]::None)
    
    $_spack_env_seen = [System.Collections.Generic.HashSet[string]]::new([System.StringComparer]::Ordinal)
    
    $_spack_env_filtered = foreach ($_spack_env_val in $_spack_env_parts) {
        if ($_spack_env_seen.Add($_spack_env_val)) {
            $val
        }
    }

    $_spack_env_new_value = $_spack_env_filtered -join $_spack_env_sep
    _spack_env_set $_spack_env_varname $_spack_env_new_value
}
