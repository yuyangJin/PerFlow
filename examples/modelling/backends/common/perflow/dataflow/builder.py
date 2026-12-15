# Copyright 2024 PerFlow Authors
# Licensed under the Apache License, Version 2.0

"""
Workflow Builder for PerFlow Dataflow Framework

This module provides a fluent API for building analysis workflows,
making it easy to compose common analysis patterns.
"""

from typing import Any, Callable, Dict, List, Optional, Tuple, Union

from .graph import DataflowGraph, DataflowNode
from .nodes import (
    LoadDataNode,
    HotspotAnalysisNode,
    BalanceAnalysisNode,
    FilterNode,
    TreeTraversalNode,
    TransformNode,
    MergeNode,
    CustomNode,
)
from .executor import GraphExecutor, ParallelExecutor, CachingExecutor


class WorkflowBuilder:
    """
    Fluent builder for creating analysis workflows.
    
    Provides a convenient API for building dataflow graphs with
    method chaining and sensible defaults.
    
    Example:
        >>> workflow = (
        ...     WorkflowBuilder("MyAnalysis")
        ...     .load_data([('rank_0.pflw', 0), ('rank_1.pflw', 1)])
        ...     .find_hotspots(top_n=10)
        ...     .analyze_balance()
        ...     .build()
        ... )
        >>> results = workflow.execute()
    """
    
    def __init__(self, name: str = "Workflow"):
        """
        Initialize the workflow builder.
        
        Args:
            name: Name for the workflow
        """
        self._name = name
        self._graph = DataflowGraph(name=name)
        self._current_node: Optional[DataflowNode] = None
        self._load_node: Optional[LoadDataNode] = None
        self._nodes: Dict[str, DataflowNode] = {}
    
    def load_data(
        self,
        sample_files: List[Tuple[str, int]],
        libmap_files: Optional[List[Tuple[str, int]]] = None,
        mode: str = 'ContextFree',
        count_mode: str = 'Both',
        concurrency_model: str = 'Serial',
        num_threads: int = 0,
        time_per_sample: float = 1000.0
    ) -> 'WorkflowBuilder':
        """
        Add a data loading node.
        
        Args:
            sample_files: List of (filepath, process_id) tuples
            libmap_files: Optional list of (filepath, process_id) tuples for library maps
            mode: Tree build mode ('ContextFree' or 'ContextAware')
            count_mode: Sample count mode ('Exclusive', 'Inclusive', or 'Both')
            concurrency_model: Concurrency model ('Serial', 'FineGrainedLock', 
                             'ThreadLocalMerge', or 'LockFree')
            num_threads: Number of threads for parallel operations (0 = auto-detect)
            time_per_sample: Estimated time per sample in microseconds
        
        Returns:
            Self for method chaining
        """
        node = LoadDataNode(
            sample_files=sample_files,
            libmap_files=libmap_files,
            mode=mode,
            count_mode=count_mode,
            concurrency_model=concurrency_model,
            num_threads=num_threads,
            time_per_sample=time_per_sample,
            name="LoadData"
        )
        
        self._graph.add_node(node)
        self._load_node = node
        self._current_node = node
        self._nodes['load'] = node
        
        return self
    
    def find_hotspots(
        self,
        top_n: int = 10,
        mode: str = 'exclusive',
        name: str = "HotspotAnalysis"
    ) -> 'WorkflowBuilder':
        """
        Add a hotspot analysis node.
        
        Args:
            top_n: Number of top hotspots to find
            mode: Analysis mode ('exclusive' or 'inclusive')
            name: Node name
        
        Returns:
            Self for method chaining
        """
        node = HotspotAnalysisNode(top_n=top_n, mode=mode, name=name)
        self._graph.add_node(node)
        
        # Connect to data source
        if self._load_node:
            self._graph.connect(self._load_node, node, 'tree')
        elif self._current_node and 'tree' in self._current_node.outputs:
            self._graph.connect(self._current_node, node, 'tree')
        
        self._current_node = node
        self._nodes['hotspots'] = node
        
        return self
    
    def analyze_balance(self, name: str = "BalanceAnalysis") -> 'WorkflowBuilder':
        """
        Add a balance analysis node.
        
        Args:
            name: Node name
        
        Returns:
            Self for method chaining
        """
        node = BalanceAnalysisNode(name=name)
        self._graph.add_node(node)
        
        # Connect to data source
        if self._load_node:
            self._graph.connect(self._load_node, node, 'tree')
        elif self._current_node and 'tree' in self._current_node.outputs:
            self._graph.connect(self._current_node, node, 'tree')
        
        self._current_node = node
        self._nodes['balance'] = node
        
        return self
    
    def filter_nodes(
        self,
        min_samples: Optional[int] = None,
        max_samples: Optional[int] = None,
        min_self_samples: Optional[int] = None,
        function_pattern: Optional[str] = None,
        library_name: Optional[str] = None,
        predicate: Optional[Callable[[Any], bool]] = None,
        name: str = "Filter"
    ) -> 'WorkflowBuilder':
        """
        Add a filter node.
        
        Args:
            min_samples: Minimum total samples threshold
            max_samples: Maximum total samples threshold  
            min_self_samples: Minimum self samples threshold
            function_pattern: Function name pattern to match
            library_name: Library name to filter by
            predicate: Custom predicate function
            name: Node name
        
        Returns:
            Self for method chaining
        """
        node = FilterNode(
            min_samples=min_samples,
            max_samples=max_samples,
            min_self_samples=min_self_samples,
            function_pattern=function_pattern,
            library_name=library_name,
            predicate=predicate,
            name=name
        )
        self._graph.add_node(node)
        
        # Connect to data source
        if self._load_node:
            self._graph.connect(self._load_node, node, 'tree')
        
        self._current_node = node
        self._nodes['filter'] = node
        
        return self
    
    def traverse(
        self,
        visitor: Callable[[Any], Any],
        order: str = 'preorder',
        stop_condition: Optional[Callable[[Any], bool]] = None,
        name: str = "Traverse"
    ) -> 'WorkflowBuilder':
        """
        Add a tree traversal node.
        
        Args:
            visitor: Function to apply to each node
            order: Traversal order ('preorder', 'postorder', 'levelorder')
            stop_condition: Optional function to stop traversal
            name: Node name
        
        Returns:
            Self for method chaining
        """
        node = TreeTraversalNode(
            visitor=visitor,
            order=order,
            stop_condition=stop_condition,
            name=name
        )
        self._graph.add_node(node)
        
        # Connect to data source
        if self._load_node:
            self._graph.connect(self._load_node, node, 'tree')
        
        self._current_node = node
        self._nodes['traverse'] = node
        
        return self
    
    def transform(
        self,
        transform_fn: Callable[[Dict[str, Any]], Dict[str, Any]],
        input_ports: Optional[Dict[str, str]] = None,
        output_ports: Optional[Dict[str, str]] = None,
        name: str = "Transform"
    ) -> 'WorkflowBuilder':
        """
        Add a transform node.
        
        Args:
            transform_fn: Function to transform inputs to outputs
            input_ports: Input port specifications
            output_ports: Output port specifications
            name: Node name
        
        Returns:
            Self for method chaining
        """
        node = TransformNode(
            transform=transform_fn,
            input_ports=input_ports,
            output_ports=output_ports,
            name=name
        )
        self._graph.add_node(node)
        self._current_node = node
        self._nodes['transform'] = node
        
        return self
    
    def custom(
        self,
        execute_fn: Callable[[Dict[str, Any]], Dict[str, Any]],
        input_ports: Optional[Dict[str, str]] = None,
        output_ports: Optional[Dict[str, str]] = None,
        name: str = "Custom"
    ) -> 'WorkflowBuilder':
        """
        Add a custom node.
        
        Args:
            execute_fn: Function to execute
            input_ports: Input port specifications
            output_ports: Output port specifications
            name: Node name
        
        Returns:
            Self for method chaining
        """
        node = CustomNode(
            execute_fn=execute_fn,
            input_ports=input_ports,
            output_ports=output_ports,
            name=name
        )
        self._graph.add_node(node)
        self._current_node = node
        self._nodes[name.lower()] = node
        
        return self
    
    def add_node(self, node: DataflowNode) -> 'WorkflowBuilder':
        """
        Add an arbitrary node to the workflow.
        
        Args:
            node: The node to add
        
        Returns:
            Self for method chaining
        """
        self._graph.add_node(node)
        self._current_node = node
        self._nodes[node.name.lower()] = node
        
        return self
    
    def connect(
        self,
        source_name: str,
        target_name: str,
        port: str,
        source_port: Optional[str] = None,
        target_port: Optional[str] = None
    ) -> 'WorkflowBuilder':
        """
        Connect two nodes by name.
        
        Args:
            source_name: Name of source node (lowercase)
            target_name: Name of target node (lowercase)
            port: Port name (or source_port/target_port for different names)
            source_port: Explicit source port name
            target_port: Explicit target port name
        
        Returns:
            Self for method chaining
        """
        source = self._nodes.get(source_name.lower())
        target = self._nodes.get(target_name.lower())
        
        if not source:
            raise ValueError(f"No node named '{source_name}' in workflow")
        if not target:
            raise ValueError(f"No node named '{target_name}' in workflow")
        
        self._graph.connect(source, target, port, source_port, target_port)
        return self
    
    def get_node(self, name: str) -> Optional[DataflowNode]:
        """Get a node by name."""
        return self._nodes.get(name.lower())

    def _analysis_node(self,node,source=None,source_port=None,target_port=None):
        if self.get_node(node.name) is not None: raise ValueError('Duplicate analysis node name: '+node.name)
        if source is not None:
            upstream=self.get_node(source)
            if upstream is None: raise ValueError('Unknown analysis source: '+source)
        self.add_node(node)
        if source is not None:
            self._graph.connect(upstream,node,source_port,source_port,target_port)
        return self

    def load_work_runs(self,directories,name='runs',after=None,allow_repetitions=False):
        """Load validated per-rank work and baseline data for multiple scales."""
        from .analysis_nodes import WorkRunsNode
        return self._analysis_node(WorkRunsNode(directories,name,after is not None,allow_repetitions),after,'prediction','prediction')

    def load_sample_profile(self,directory,executable,name='profile'):
        """Read actual PFLW files and resolve application frames from symbols."""
        from .analysis_nodes import SampleProfileNode
        return self._analysis_node(SampleProfileNode(directory,executable,name))

    def find_profile_hotspots(self,top_n=10,source='profile',name='profile_hotspots'):
        from .analysis_nodes import ProfileHotspotsNode
        return self._analysis_node(ProfileHotspotsNode(top_n,name),source,'profile','profile')

    def analyze_profile_balance(self,threshold_pct=10.0,source='profile',name='profile_balance'):
        from .analysis_nodes import ProfileBalanceNode
        return self._analysis_node(ProfileBalanceNode(threshold_pct,name),source,'profile','profile')

    def analyze_scalability(self,weak=True,efficiency_threshold=0.9,source='runs',name='work_scalability'):
        from .analysis_nodes import WorkScalabilityNode
        return self._analysis_node(WorkScalabilityNode(weak,efficiency_threshold,name),source,'runs','runs')

    def model_components(self,freeze_path,cores_per_domain=32,variability=True,source='runs',name='component_model',platform=None,progress_source=None):
        """Estimate work/costs from training runs, then freeze parameters before prediction."""
        from .analysis_nodes import TrainComponentsNode
        self._analysis_node(TrainComponentsNode(freeze_path,cores_per_domain,variability,name,platform,progress_source is not None),source,'runs','runs')
        if progress_source is not None:self.connect(progress_source,name,'policy')
        return self

    def calibrate_mpi_progress(self,path,name='progress_calibration'):
        from .analysis_nodes import CalibrateMPIProgressNode
        return self._analysis_node(CalibrateMPIProgressNode(path,name))

    def apply_mpi_progress(self,freeze_path,source='component_model',policy_source='progress_calibration',name='progress_model'):
        """Freeze a new communication policy while preserving calibrated compute parameters."""
        from .analysis_nodes import ApplyMPIProgressNode
        self._analysis_node(ApplyMPIProgressNode(freeze_path,name),source,'model','model')
        return self.connect(policy_source,name,'policy')

    def load_native_cost_observations(self,native_directory,counter_directory,name='native_cost_observations'):
        from .analysis_nodes import NativeCostObservationsNode
        return self._analysis_node(NativeCostObservationsNode(native_directory,counter_directory,name))

    def calibrate_native_costs(self,freeze_path,source='component_model',observations='native_cost_observations',name='native_cost_model'):
        from .analysis_nodes import CalibrateNativeCostsNode
        self._analysis_node(CalibrateNativeCostsNode(freeze_path,name),source,'model','model')
        return self.connect(observations,name,'observations')

    def load_frozen_model(self,path,name='component_model'):
        from .analysis_nodes import FrozenModelNode
        return self._analysis_node(FrozenModelNode(path,name))

    def predict_components(self,processes,source='component_model',name='prediction'):
        from .analysis_nodes import PredictComponentsNode
        return self._analysis_node(PredictComponentsNode(processes,name),source,'model','model')

    def validate_predictions(self,directory,source='prediction',name='validation'):
        from .analysis_nodes import ValidatePredictionNode
        return self._analysis_node(ValidatePredictionNode(directory,name),source,'prediction','prediction')

    def load_sampling_results(self,directory,executables,name='sampling_collection'):
        from .analysis_nodes import SamplingCollectionNode
        return self._analysis_node(SamplingCollectionNode(directory,executables,name))

    def verify_sampling(self,source='sampling_collection',name='adaptive_acceptance'):
        from .analysis_nodes import AdaptiveAcceptanceNode
        return self._analysis_node(AdaptiveAcceptanceNode(name),source,'collection','collection')

    def verify_phase_response(self,source='sampling_collection',name='phase_response'):
        from .analysis_nodes import PhaseResponseNode
        return self._analysis_node(PhaseResponseNode(name),source,'collection','collection')

    def report_analysis(self,parts,output_path=None,name='report'):
        """Join named output ports: parts maps report labels to (node, port)."""
        from .analysis_nodes import AnalysisReportNode
        sources={label:(self.get_node(node),port) for label,(node,port) in parts.items()}
        if any(node is None for node,port in sources.values()): raise ValueError('Unknown report source')
        types={label:node.outputs[port] for label,(node,port) in sources.items()}
        report=AnalysisReportNode(types,output_path,name); self.add_node(report)
        for label,(node,port) in sources.items(): self._graph.connect(node,report,port,port,label)
        return self

    def load_control_runs(self,root,case,repetitions=3,name='control_runs'):
        from .analysis_nodes import ControlRunsNode
        return self._analysis_node(ControlRunsNode(root,case,repetitions,name))

    def analyze_control_balance(self,threshold_pct=10,source='control_runs',name='control_balance'):
        from .analysis_nodes import ControlBalanceNode
        return self._analysis_node(ControlBalanceNode(threshold_pct,name),source,'runs','runs')

    def analyze_control_scalability(self,efficiency_threshold=0.9,source='control_runs',name='control_scalability'):
        from .analysis_nodes import ControlScalabilityNode
        return self._analysis_node(ControlScalabilityNode(efficiency_threshold,name),source,'runs','runs')

    def load_dependency_trace(self,directory,name='dependency_trace'):
        from .analysis_nodes import DependencyTraceNode
        return self._analysis_node(DependencyTraceNode(directory,name))

    def diagnose_waits(self,executable,top_n=20,source='dependency_trace',name='wait_causes',model_source=None):
        from .analysis_nodes import WaitCauseNode
        self._analysis_node(WaitCauseNode(executable,top_n,name,model_source is not None),source,'trace','trace')
        if model_source is not None:self.connect(model_source,name,'model')
        return self

    def load_frozen_prediction(self,path,name='prediction'):
        from .analysis_nodes import FrozenPredictionNode
        return self._analysis_node(FrozenPredictionNode(path,name))

    def extract_work_components(self,executable,source='runs',name='components'):
        from .analysis_nodes import ExtractComponentsNode
        return self._analysis_node(ExtractComponentsNode(executable,name),source,'runs','runs')

    def analyze_component_balance(self,processes=None,threshold_pct=10,source='components',name='component_balance'):
        from .analysis_nodes import ComponentBalanceNode
        return self._analysis_node(ComponentBalanceNode(processes,threshold_pct,name),source,'components','components')

    def analyze_component_scalability(self,efficiency_threshold=0.9,source='components',name='component_scalability'):
        from .analysis_nodes import ComponentScalabilityNode
        return self._analysis_node(ComponentScalabilityNode(efficiency_threshold,name),source,'components','components')

    def validate_component_details(self,source='components',prediction='prediction',name='component_validation'):
        from .analysis_nodes import ComponentValidationNode
        self._analysis_node(ComponentValidationNode(name),source,'components','components')
        return self.connect(prediction,name,'prediction')
    
    def build(self) -> DataflowGraph:
        """
        Build and return the dataflow graph.
        
        Returns:
            The constructed DataflowGraph
        """
        return self._graph
    
    def execute(
        self,
        executor: Optional[GraphExecutor] = None,
        parallel: bool = False,
        caching: bool = False,
        **kwargs
    ) -> Dict[str, Dict[str, Any]]:
        """
        Build and execute the workflow.
        
        Args:
            executor: Optional custom executor
            parallel: If True, use parallel executor
            caching: If True, use caching executor
            **kwargs: Additional arguments for executor
        
        Returns:
            Dictionary mapping node IDs to their outputs
        """
        if executor is None:
            if caching:
                executor = CachingExecutor()
            elif parallel:
                executor = ParallelExecutor()
            else:
                executor = GraphExecutor()
        
        return self._graph.execute(executor=executor, **kwargs)


def create_hotspot_workflow(
    sample_files: List[Tuple[str, int]],
    libmap_files: Optional[List[Tuple[str, int]]] = None,
    top_n: int = 10
) -> DataflowGraph:
    """
    Create a simple hotspot analysis workflow.
    
    Args:
        sample_files: List of (filepath, process_id) tuples
        libmap_files: Optional library map files
        top_n: Number of hotspots to find
    
    Returns:
        Configured DataflowGraph
    """
    return (
        WorkflowBuilder("HotspotAnalysis")
        .load_data(sample_files, libmap_files)
        .find_hotspots(top_n=top_n)
        .build()
    )


def create_balance_workflow(
    sample_files: List[Tuple[str, int]],
    libmap_files: Optional[List[Tuple[str, int]]] = None
) -> DataflowGraph:
    """
    Create a workload balance analysis workflow.
    
    Args:
        sample_files: List of (filepath, process_id) tuples
        libmap_files: Optional library map files
    
    Returns:
        Configured DataflowGraph
    """
    return (
        WorkflowBuilder("BalanceAnalysis")
        .load_data(sample_files, libmap_files)
        .analyze_balance()
        .build()
    )


def create_full_analysis_workflow(
    sample_files: List[Tuple[str, int]],
    libmap_files: Optional[List[Tuple[str, int]]] = None,
    top_n: int = 10
) -> DataflowGraph:
    """
    Create a comprehensive analysis workflow with hotspots and balance.
    
    Args:
        sample_files: List of (filepath, process_id) tuples
        libmap_files: Optional library map files
        top_n: Number of hotspots to find
    
    Returns:
        Configured DataflowGraph
    """
    return (
        WorkflowBuilder("FullAnalysis")
        .load_data(sample_files, libmap_files)
        .find_hotspots(top_n=top_n, name="ExclusiveHotspots")
        .find_hotspots(top_n=top_n, mode='inclusive', name="InclusiveHotspots")
        .analyze_balance()
        .build()
    )
