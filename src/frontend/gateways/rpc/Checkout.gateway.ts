// Copyright The OpenTelemetry Authors
// SPDX-License-Identifier: Apache-2.0

import { ChannelCredentials } from '@grpc/grpc-js';
import { readFileSync } from 'fs';
import { CheckoutServiceClient, PlaceOrderRequest, PlaceOrderResponse } from '../../protos/demo';

const { CHECKOUT_SERVICE_ADDR = '' } = process.env;

let client: CheckoutServiceClient;

const CheckoutGateway = () => ({
  placeOrder(order: PlaceOrderRequest) {
    client ??= new CheckoutServiceClient(
      CHECKOUT_SERVICE_ADDR,
      ChannelCredentials.createSsl(readFileSync('/run/grpc-ca/ca.crt'))
    );
    return new Promise<PlaceOrderResponse>((resolve, reject) =>
      client.placeOrder(order, (error, response) => (error ? reject(error) : resolve(response)))
    );
  },
});

export default CheckoutGateway();
