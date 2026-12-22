# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

# _spack_env_separator_exists sep
#
# Fails if separator argument was not supplied
_spack_env_separator_exists() {
    if [ -z "$1" ]; then
        echo "Missing argument: separator"
        exit 1
    fi
}

# _spack_env_varname_is_empty varname
#
# Return whether the variable varname is unset or set to the empty string.
_spack_env_varname_is_empty() {
    _spack_env_varname="$1"

    eval "test -z \"\${${_spack_env_varname}:-}\""
}

# _spack_env_set varname value
#
# Set the varname variable to value.
_spack_env_set() {
    _spack_env_varname="$1"
    _spack_env_value="$2"

    export $_spack_env_varname="$_spack_env_value"
}

# _spack_env_unset varname
#
# Unset varname in the environment.
_spack_env_unset() {
    _spack_env_varname="$1"

    unset "$_spack_env_varname"
}

# _spack_env_append varname value sep
#
# Append value to the flag list in variable varname.
# The list in varname is separated by the sep character.
_spack_env_append() {
    _spack_env_varname="$1"
    _spack_env_value="$2"
    _spack_env_sep="$3"

   _spack_env_separator_exists "$_spack_env_sep" || return

    if _spack_env_varname_is_empty "$_spack_env_varname"; then
        export $_spack_env_varname="$_spack_env_value"
    else
        eval "_spack_env_current=\"\${${_spack_env_varname}}\""
        export $_spack_env_varname="$_spack_env_current$_spack_env_sep$_spack_env_value"
    fi
}

# _spack_env_prepend varname value sep
#
# Prepend value to the flag list in variable varname.
# The list in varname is separated by the sep character.
_spack_env_prepend() { # if not exporting then use lowercase
    _spack_env_varname="$1"
    _spack_env_value="$2"
    _spack_env_sep="$3"

   _spack_env_separator_exists "$_spack_env_sep" || return

   if _spack_env_varname_is_empty "$_spack_env_varname"; then
        export $_spack_env_varname="$_spack_env_value"
    else
        eval "_spack_env_current=\"\${${_spack_env_varname}}\""
        export $_spack_env_varname="$_spack_env_value$_spack_env_sep$_spack_env_current"
    fi
}

# _spack_env_remove_value varname value sep
#
# Remove value from the flag list in variable varname.
# The list in varname is separated by the sep character.
_spack_env_remove_value() {
    _spack_env_varname="$1"
    _spack_env_value="$2"
    _spack_env_sep="$3"

    _spack_env_separator_exists "$_spack_env_sep" || return

    eval "_spack_env_remaining=\"\${${_spack_env_varname}}\""
    _spack_env_accumulator=""

    while [ -n "$_spack_env_remaining" ]; do
        if [ "$_spack_env_remaining" = "${_spack_env_remaining#*$_spack_env_sep}" ]; then
            _spack_env_val="$_spack_env_remaining"
            _spack_env_remaining=""
        else
            _spack_env_val="${_spack_env_remaining%%$_spack_env_sep*}"
            _spack_env_remaining="${_spack_env_remaining#*$_spack_env_sep}"
        fi

        if [ "$_spack_env_val" != "$_spack_env_value" ]; then
            if [ -z "$_spack_env_accumulator" ]; then
                _spack_env_accumulator="$_spack_env_val"
            else
                _spack_env_accumulator="$_spack_env_accumulator$_spack_env_sep$_spack_env_val"
            fi
        fi
    done

    export $_spack_env_varname="$_spack_env_accumulator"
}

# _spack_env_remove_first varname value sep
#
# Remove the first value from the flag list in variable varname.
# The list in varname is separated by the sep character.
_spack_env_remove_first() {
    _spack_env_varname="$1"
    _spack_env_value="$2"
    _spack_env_sep="$3"

    _spack_env_separator_exists "$_spack_env_sep" || return

    eval "_spack_env_remaining=\"\${${_spack_env_varname}}\""
    _spack_env_accumulator=""

    while [ -n "$_spack_env_remaining" ]; do
        if [ "$_spack_env_remaining" = "${_spack_env_remaining#*$_spack_env_sep}" ]; then
            _spack_env_val="$_spack_env_remaining"
            _spack_env_remaining=""
        else
            _spack_env_val="${_spack_env_remaining%%$_spack_env_sep*}"
            _spack_env_remaining="${_spack_env_remaining#*$_spack_env_sep}"
        fi

        if [ "$_spack_env_val" = "$_spack_env_value" ]; then
            if [ -n "$_spack_env_remaining" ]; then
                if [ -z "$_spack_env_accumulator" ]; then
                    _spack_env_accumulator="$_spack_env_remaining"
                else
                    _spack_env_accumulator="$_spack_env_accumulator$_spack_env_sep$_spack_env_remaining"
                fi
            fi
            break
        else
            if [ -z "$_spack_env_accumulator" ]; then
                _spack_env_accumulator="$_spack_env_val"
            else
                _spack_env_accumulator="$_spack_env_accumulator$_spack_env_sep$_spack_env_val"
            fi
        fi
    done

    export $_spack_env_varname="$_spack_env_accumulator"
}

# _spack_env_remove_last varname value sep
#
# Remove the last value from the flag list in variable varname.
# The list in varname is separated by the sep character.
_spack_env_remove_last() {
    _spack_env_varname="$1"
    _spack_env_value="$2"
    _spack_env_sep="$3"

    _spack_env_separator_exists "$_spack_env_sep" || return

    eval "_spack_env_remaining=\"\${${_spack_env_varname}}\""

    _spack_env_omit_last_match=""
    _spack_env_accumulator=""

    while [ -n "$_spack_env_remaining" ]; do
        # Extract first element
        if [ "$_spack_env_remaining" = "${_spack_env_remaining#*$_spack_env_sep}" ]; then
            _spack_env_val="$_spack_env_remaining"
            _spack_env_remaining=""
        else
            _spack_env_val="${_spack_env_remaining%%$_spack_env_sep*}"
            _spack_env_remaining="${_spack_env_remaining#*$_spack_env_sep}"
        fi

        if [ "$_spack_env_val" = "$_spack_env_value" ]; then
            if [ -z "$_spack_env_accumulator" ]; then
                _spack_env_accumulator="$_spack_env_val"
            else
                _spack_env_omit_last_match="$_spack_env_accumulator"
                _spack_env_accumulator="$_spack_env_accumulator$_spack_env_sep$_spack_env_val"
            fi
        else
            if [ -z "$_spack_env_omit_last_match" ]; then
                _spack_env_omit_last_match="$_spack_env_val"
            else
                _spack_env_omit_last_match="$_spack_env_omit_last_match$_spack_env_sep$_spack_env_val"
            fi

            if [ -z "$_spack_env_accumulator" ]; then
                _spack_env_accumulator="$_spack_env_val"
            else
                _spack_env_accumulator="$_spack_env_accumulator$_spack_env_sep$_spack_env_val"
            fi
        fi
    done

    export $_spack_env_varname="$_spack_env_omit_last_match"
}

# _spack_env_prune_duplicate varname sep
#
# Remove duplicate elements from the list in variable
# varname, preserving precedence.
#
# The list in varname is separated by the sep character.
_spack_env_prune_duplicates() {
    _spack_env_varname="$1"
    _spack_env_sep="$2"

    _spack_env_separator_exists "$_spack_env_sep" || return

    eval "_spack_env_remaining=\"\${${_spack_env_varname}:-}\""
    _spack_env_accumulator=""
    _spack_env_seen="$_spack_env_sep"

    while [ -n "$_spack_env_remaining" ]; do
        # Extract first element
        if [ "$_spack_env_remaining" = "${_spack_env_remaining#*$_spack_env_sep}" ]; then
            _spack_env_val="$_spack_env_remaining"
            _spack_env_remaining=""
        else
            _spack_env_val="${_spack_env_remaining%%$_spack_env_sep*}"
            _spack_env_remaining="${_spack_env_remaining#*$_spack_env_sep}"
        fi

        # Check if we've seen this value before
        case "$_spack_env_seen" in
            *"$_spack_env_sep$_spack_env_val$_spack_env_sep"*)
                # Already seen, skip it
                ;;
            *)
                # New value, add it
                _spack_env_seen="$_spack_env_seen$_spack_env_val$_spack_env_sep"
                if [ -z "$_spack_env_accumulator" ]; then
                    _spack_env_accumulator="$_spack_env_val"
                else
                    _spack_env_accumulator="$_spack_env_accumulator$_spack_env_sep$_spack_env_val"
                fi
                ;;
        esac
    done

    export $_spack_env_varname="$_spack_env_accumulator"
}
