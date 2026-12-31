# Copyright Spack Project Developers. See COPYRIGHT file for details.
#
# SPDX-License-Identifier: (Apache-2.0 OR MIT)

function _spack_env_set -a _spack_env_name _spack_env_value
    set -gx $_spack_env_name "$_spack_env_value"
    return 0
end

function _spack_env_unset -a _spack_env_name
    set -e "$_spack_env_name"
    return 0
end

function _spack_env_append -a _spack_env_name _spack_env_value _spack_env_sep
    if test -n "$$_spack_env_name"
        set -gx $_spack_env_name "$$_spack_env_name$_spack_env_sep$_spack_env_value"
    else
        set -gx $_spack_env_name "$_spack_env_value"
    end
    return 0
end

function _spack_env_prepend -a _spack_env_name _spack_env_value _spack_env_sep
    if test -n "$$_spack_env_name"
        set -gx $_spack_env_name "$_spack_env_value$_spack_env_sep$$_spack_env_name"
    else
        set -gx $_spack_env_name "$_spack_env_value"
    end
    return 0
end

function _spack_env_remove_value -a _spack_env_name _spack_env_value _spack_env_sep
    set -l _spack_env_as_list (string split $_spack_env_sep -- $$_spack_env_name)
    while true
        if set _spack_env_index (contains --index -- $_spack_env_value $_spack_env_as_list)
            set -e _spack_env_as_list[$_spack_env_index]
        else
            break
        end
    end
    set -gx $_spack_env_name (string join -- $_spack_env_sep $_spack_env_as_list)
    return 0
end

function _spack_env_remove_first -a _spack_env_name _spack_env_value _spack_env_sep
    set -l _spack_env_as_list (string split $_spack_env_sep -- $$_spack_env_name)
    if set _spack_env_index (contains --index -- $_spack_env_value $_spack_env_as_list)
        set -e _spack_env_as_list[$_spack_env_index]
    end
    set -gx $_spack_env_name (string join -- $_spack_env_sep $_spack_env_as_list)
    return 0
end

function _spack_env_remove_last -a _spack_env_name _spack_env_value _spack_env_sep
    set -l _spack_env_as_list (string split $_spack_env_sep -- $$_spack_env_name)

    # reverse list order
    set -l _spack_env_reversed_list
    for _spack_env_element in $_spack_env_as_list
        set -p _spack_env_reversed_list $_spack_env_element
    end

    # remove first matching element
    if set _spack_env_index (contains --index -- $_spack_env_value $_spack_env_reversed_list)
        set -e _spack_env_reversed_list[$_spack_env_index]
    end

    # reverse list order
    set -l _spack_env_as_list
    for _spack_env_element in $_spack_env_reversed_list
        set -p _spack_env_as_list $_spack_env_element
    end

    set -gx $_spack_env_name (string join -- $_spack_env_sep $_spack_env_as_list)
    return 0
end

function _spack_env_prune_duplicates -a _spack_env_name _spack_env_sep
    set -l _spack_env_as_list (string split $_spack_env_sep -- $$_spack_env_name)
    set -l _spack_env_new_list

    for _spack_env_element in $_spack_env_as_list
        if not contains -- $_spack_env_element $_spack_env_new_list
            set -a _spack_env_new_list $_spack_env_element
        end
    end

    set -gx $_spack_env_name (string join -- $_spack_env_sep $_spack_env_new_list)
    return 0
end
