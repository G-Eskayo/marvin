# @author
# @category Search.InstructionPattern
# @keybinding
# @menupath Tools.Export Triage
# @toolbar

"""
Ghidra post-analysis script for exporting triage data.

Runs after analyzeHeadless completes analysis and exports:
- Functions (name, address, size)
- Strings (string content, address)
- Imports (external function names)

Output format matches r2_triage for consistency.
Writes JSON to stdout.
"""

import json
import sys
from ghidra.program.model.address import AddressSet
from ghidra.program.model.listing import CodeUnit


def export_functions():
    """Export function list from the program."""
    functions = []
    function_manager = currentProgram.getFunctionManager()

    for func in function_manager.getFunctions(True):
        functions.append({
            "name": func.getName(),
            "addr": int(func.getEntryPoint().getOffset()),
            "size": func.getBody().getNumAddresses()
        })

    return functions


def export_strings():
    """Export strings from the program."""
    strings = []
    listing = currentProgram.getListing()
    data_manager = currentProgram.getDataManager()

    for data in data_manager.getDefinedData(AddressSet(currentProgram.getMemory()), True):
        if data.isString():
            try:
                string_value = data.getValue()
                if isinstance(string_value, str):
                    strings.append({
                        "string": string_value,
                        "addr": int(data.getAddress().getOffset()),
                        "size": data.getLength()
                    })
            except:
                pass

    return strings


def export_imports():
    """Export external function references (imports)."""
    imports = set()
    external_manager = currentProgram.getExternalManager()

    for library in external_manager.getExternalLibraries():
        for namespace in library.getNamespaces():
            for symbol in currentProgram.getSymbolTable().getSymbols(namespace):
                if symbol.isExternal():
                    imports.add(symbol.getName())

    return sorted(list(imports))


def main():
    """Main export function."""
    if currentProgram is None:
        return

    result = {
        "functions": export_functions(),
        "strings": export_strings(),
        "imports": export_imports()
    }

    # Output JSON to stdout
    print(json.dumps(result))


if __name__ == "__main__":
    main()
