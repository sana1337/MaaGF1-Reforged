# Derived from this bundle's MaaGF1/agent/action/matlab.py.
# Class bodies retain their original semantics; network/server registration omitted.
import time, math, json, gc
from typing import Dict, Any, Optional
from maa.custom_action import CustomAction
from maa.context import Context
def MaaLog_Debug(message):
    if 'Error' in message or 'ERROR' in message:
        print(message, flush=True)
MaaLog_Info = MaaLog_Debug
class _MatlabEngine:
    """
    Singleton engine providing Turing-complete calculation environment.
    Stores variables and executes syntax.
    """

    def __init__(self):
        self.variables: Dict[str, Any] = {}
        self._call_count = 0
        MaaLog_Debug('_MatlabEngine initialized')

    def _get_context(self) -> Dict[str, Any]:
        """
        Construct the execution context.
        Injects built-in functions and current variables.
        """
        ctx = self.variables.copy()
        ctx['_get_time'] = time.time()
        ctx['math'] = math
        ctx['abs'] = abs
        ctx['round'] = round
        ctx['min'] = min
        ctx['max'] = max
        ctx['int'] = int
        ctx['float'] = float
        ctx['str'] = str
        return ctx

    def update_variables(self, ctx: Dict[str, Any]):
        """
        Persist variables from context back to storage.
        Filters out built-ins and temporary system vars.
        """
        protected_keys = ['_get_time', 'math', '__builtins__', 'abs', 'round', 'min', 'max', 'int', 'float', 'str']
        for k, v in ctx.items():
            if k not in protected_keys:
                self.variables[k] = v

    def clear(self, target: str):
        """Memory management"""
        if target == 'all':
            self.variables.clear()
            MaaLog_Debug('MatlabEngine memory cleared (all)')
        elif target in self.variables:
            del self.variables[target]
            MaaLog_Debug(f'MatlabEngine variable cleared: {target}')

    def execute_command(self, syntax: str) -> bool:
        """
        Execute assignment or void function (e.g., "A = 1 + 2")
        """
        try:
            self._call_count += 1
            if syntax.strip().startswith('clear '):
                target = syntax.strip().split(' ', 1)[1].strip()
                self.clear(target)
                return True
            ctx = self._get_context()
            exec(syntax, {'__builtins__': {}}, ctx)
            self.update_variables(ctx)
            if self._call_count % 100 == 0:
                gc.collect()
            return True
        except Exception as e:
            MaaLog_Debug(f"Matlab Execution Error: '{syntax}' -> {e}")
            return False

    def evaluate_condition(self, syntax: str) -> bool:
        """
        Evaluate boolean expression (e.g., "A > 10")
        """
        try:
            ctx = self._get_context()
            result = eval(syntax, {'__builtins__': {}}, ctx)
            return bool(result)
        except Exception as e:
            MaaLog_Debug(f"Matlab Evaluation Error: '{syntax}' -> {e}")
            return False

    def get_variable(self, name: str) -> Any:
        """External access to variables (e.g. for logging)"""
        return self.variables.get(name, None)
_matlab_engine = _MatlabEngine()
class _MatlabAction(CustomAction):
    """
    Action wrapper for MatlabEngine.
    Handles JSON parsing and Context flow control.
    """

    def __init__(self):
        super().__init__()
        self._action_count = 0
        MaaLog_Debug('_MatlabAction singleton created')

    def run(self, context: Context, argv: CustomAction.RunArg) -> bool:
        try:
            self._action_count += 1
            MaaLog_Debug(f'=== [Matlab] Run Start (Count: {self._action_count}) ===')
            if not argv:
                MaaLog_Debug('[Matlab] Error: argv is None')
                return CustomAction.RunResult(success=False)
            MaaLog_Debug(f'[Matlab] Node Name: {argv.node_name}')
            param = argv.custom_action_param
            MaaLog_Debug(f'[Matlab] Raw Param Type: {type(param)}')
            MaaLog_Debug(f'[Matlab] Raw Param Value: {param}')
            if isinstance(param, str):
                try:
                    param = json.loads(param)
                    MaaLog_Debug('[Matlab] JSON parsed successfully')
                except json.JSONDecodeError as e:
                    MaaLog_Debug(f'[Matlab] JSON Error: {e}')
                    return CustomAction.RunResult(success=False)
            if not isinstance(param, dict):
                MaaLog_Debug(f'[Matlab] Error: Param is {type(param)}, expected dict')
                return CustomAction.RunResult(success=False)
            syntax = param.get('syntax', '')
            MaaLog_Debug(f"[Matlab] Syntax: '{syntax}'")
            if not syntax:
                MaaLog_Debug('[Matlab] Empty syntax, returning True')
                return CustomAction.RunResult(success=True)
            target_true = param.get('true')
            target_false = param.get('false')
            MaaLog_Debug(f'[Matlab] Targets -> True: {target_true}, False: {target_false}')
            if target_true or target_false:
                MaaLog_Debug('[Matlab] Entering Logic Mode')
                try:
                    result = _matlab_engine.evaluate_condition(syntax)
                    MaaLog_Debug(f'[Matlab] Evaluation Result: {result} (Type: {type(result)})')
                except Exception as e:
                    MaaLog_Debug(f'[Matlab] Engine Eval Exception: {e}')
                    return CustomAction.RunResult(success=False)
                target_node = None
                if result:
                    if target_true:
                        target_node = target_true
                        MaaLog_Debug(f'[Matlab] Condition TRUE. Target: {target_node}')
                    else:
                        MaaLog_Debug('[Matlab] Condition TRUE. No Target.')
                elif target_false:
                    target_node = target_false
                    MaaLog_Debug(f'[Matlab] Condition FALSE. Target: {target_node}')
                else:
                    MaaLog_Debug('[Matlab] Condition FALSE. No Target.')
                if target_node:
                    if not isinstance(target_node, str):
                        MaaLog_Debug(f'[Matlab] Error: Target node is not string! It is {type(target_node)}')
                        target_node = str(target_node)
                    MaaLog_Debug(f'[Matlab] Attempting override_next to: {target_node}')
                    try:
                        context.override_next(argv.node_name, [target_node])
                        MaaLog_Debug('[Matlab] override_next called successfully')
                    except Exception as e:
                        MaaLog_Debug(f'[Matlab] Context Override Exception: {e}')
                        return CustomAction.RunResult(success=False)
            else:
                MaaLog_Debug('[Matlab] Entering Execution Mode')
                try:
                    success = _matlab_engine.execute_command(syntax)
                    MaaLog_Debug(f'[Matlab] Execution Success: {success}')
                    if not success:
                        return CustomAction.RunResult(success=False)
                except Exception as e:
                    MaaLog_Debug(f'[Matlab] Engine Exec Exception: {e}')
                    return CustomAction.RunResult(success=False)
            MaaLog_Debug('=== [Matlab] Run Finished Successfully ===')
            return CustomAction.RunResult(success=True)
        except Exception as e:
            import traceback
            tb = traceback.format_exc()
            MaaLog_Debug(f'MatlabAction CRITICAL UNCAUGHT ERROR: {e}')
            MaaLog_Debug(f'Traceback: {tb}')
            return CustomAction.RunResult(success=False)
