#!/usr/bin/env python3
"""
tour_validator - validator node for Education/GuidedTour (TIAGo's lab tour).

Serves rodeo_interfaces/srv/ValidateProof at validate/tour (in the oracle's
namespace: /oracle/validate/tour). It reads the proof bag with rosbag2 and
applies the tour rules (started by a person, stops, speech, completion,
positions where measured); see oracle/oracle_node/validators/tour.py.
"""
from __future__ import annotations

import traceback
from types import SimpleNamespace

import rclpy
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node

from oracle_node.validators.tour import validate
from rodeo_interfaces.srv import ValidateProof

from rodeo_oracle.bag_reader import read_proof


class TourValidator(Node):
    def __init__(self):
        super().__init__("tour_validator")
        self.create_service(ValidateProof, "validate/tour", self.on_validate)
        self.get_logger().info("tour validator ready (Education/GuidedTour)")

    def on_validate(self, req, res):
        try:
            proof = read_proof(req.proof_path)
            task = SimpleNamespace(id=req.task_id, category=req.category, task_type=req.task_type,
                                   executor=req.executor, creator=req.creator)
            v = validate(SimpleNamespace(task=task, proof=proof,
                                         service_desc=req.service_description, settings=None))
            res.ok, res.reason, res.lines = bool(v.ok), v.reason[:128], list(v.lines)
        except Exception as e:  # noqa: BLE001
            self.get_logger().error(traceback.format_exc())
            res.ok, res.reason, res.lines = False, f"Validator error, {e}"[:128], [f"  FAIL  {e}"]
        self.get_logger().info(f"task {req.task_id}: {'OK' if res.ok else 'FAIL ' + res.reason}")
        return res


def main(args=None):
    rclpy.init(args=args)
    node = TourValidator()
    try:
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == "__main__":
    main()
