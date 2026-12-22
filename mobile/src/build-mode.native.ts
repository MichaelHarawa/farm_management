import Constants from 'expo-constants';
import { NativeModules } from 'react-native';
import { localAcceptanceEnabled, phase4PilotEnabled, phase5PilotEnabled, phase6EvidenceEnabled, phase6BoundaryEnabled } from './build-mode-policy';

const extra = Constants.expoConfig?.extra;
export const phase4Pilot = extra?.localAcceptance === true && phase4PilotEnabled(extra?.environment, extra?.apiBaseUrl, extra?.phase4Pilot, NativeModules.FarmBuildInfo);
export const phase5Pilot = extra?.localAcceptance === true && phase5PilotEnabled(extra?.environment, extra?.apiBaseUrl, extra?.phase5Pilot, NativeModules.FarmBuildInfo);
export const phase6Boundary = extra?.localAcceptance === true && extra?.phase4Pilot === false && extra?.phase5Pilot === false &&
  extra?.phase6Evidence === false && phase6BoundaryEnabled(extra?.environment, extra?.apiBaseUrl, extra?.phase6Boundary, NativeModules.FarmBuildInfo);
export const phase6Evidence = extra?.phase6Boundary !== true && extra?.localAcceptance === true && extra?.phase4Pilot === false && extra?.phase5Pilot === false &&
  phase6EvidenceEnabled(extra?.environment, extra?.apiBaseUrl, extra?.phase6Evidence, NativeModules.FarmBuildInfo);
export const localAcceptance = phase4Pilot || phase5Pilot || phase6Evidence || phase6Boundary || localAcceptanceEnabled(extra?.environment, extra?.apiBaseUrl, extra?.localAcceptance, NativeModules.FarmBuildInfo);
export const developmentChecksEnabled = __DEV__ || localAcceptance;
